"""Client used by FastAPI to invoke the agent running on AgentCore (or a local wrapper).

Two modes, selected by settings (in-process ``ask_agent`` remains the fallback):
- ``AGENTCORE_LOCAL_URL`` (e.g. ``http://127.0.0.1:18080``): plain HTTP POST to
  ``/invocations`` for local split testing before deploying to AWS.
- ``AGENTCORE_RUNTIME_ARN``: SigV4 ``boto3.client("bedrock-agentcore")
  .invoke_agent_runtime`` against Amazon Bedrock AgentCore Runtime.

boto3 is synchronous: both ``invoke_agent_runtime`` and ``StreamingBody.read()``
run inside ``asyncio.to_thread`` so FastAPI's event loop is never blocked.
A per-user asyncio.Lock serializes turns for the same user (AgentCore rejects
concurrent calls on the same ``runtimeSessionId`` with HTTP 409), while different
users run in parallel.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from telegram_bot.core.config import get_settings

logger = logging.getLogger(__name__)

_boto_client = None
_locks_guard = asyncio.Lock()
_session_locks: dict[str, asyncio.Lock] = {}


def is_remote_agent_configured() -> bool:
    settings = get_settings()
    return bool(
        (settings.agentcore_local_url or "").strip()
        or (settings.agentcore_runtime_arn or "").strip()
    )


def _get_boto_client():
    global _boto_client
    if _boto_client is None:
        settings = get_settings()
        _boto_client = boto3.client(
            "bedrock-agentcore",
            region_name=settings.agentcore_region or settings.aws_region,
            config=Config(
                connect_timeout=10,
                read_timeout=settings.agentcore_invoke_timeout,
                retries={"max_attempts": 2, "mode": "standard"},
            ),
        )
    return _boto_client


def _session_id_for_user(user_id: int) -> str:
    # 64 hex chars: matches AgentCore runtimeSessionId pattern and length rules.
    return hashlib.sha256(f"tg-agent-session:{user_id}".encode("utf-8")).hexdigest()


async def _lock_for(session_id: str) -> asyncio.Lock:
    async with _locks_guard:
        lock = _session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            if len(_session_locks) >= 10000:
                _session_locks.clear()
            _session_locks[session_id] = lock
        return lock


def _parse_response(raw: bytes) -> str:
    data = json.loads(raw.decode("utf-8")) if raw else {}
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        if isinstance(data.get("response"), str):
            return data["response"]
        output = data.get("output")
        if isinstance(output, dict):
            return str(output.get("response") or output.get("text") or output)
    return str(data)


def _invoke_boto3_sync(payload_bytes: bytes, session_id: str) -> str:
    settings = get_settings()
    resp = _get_boto_client().invoke_agent_runtime(
        agentRuntimeArn=settings.agentcore_runtime_arn,
        runtimeSessionId=session_id,
        contentType="application/json",
        accept="application/json",
        qualifier="DEFAULT",
        payload=payload_bytes,
        # Do not pass runtimeUserId: that requires an extra IAM action
        # (bedrock-agentcore:InvokeAgentRuntimeForUser).
    )
    return _parse_response(resp["response"].read())


async def invoke_remote_agent(
    *,
    messages: list[tuple[str, str]],
    user_id: int,
    conversation_id: int | None = None,
    chat_id: int | None = None,
) -> str:
    settings = get_settings()
    session_id = _session_id_for_user(user_id)
    payload: dict[str, Any] = {
        "messages": [[role, content] for role, content in messages],
        "user_id": user_id,
        "conversation_id": conversation_id,
        "chat_id": chat_id,
    }

    lock = await _lock_for(session_id)
    async with lock:
        if (settings.agentcore_local_url or "").strip():
            base = settings.agentcore_local_url.strip().rstrip("/")
            url = base if base.endswith("/invocations") else f"{base}/invocations"
            async with httpx.AsyncClient(timeout=settings.agentcore_invoke_timeout) as client:
                resp = await client.post(url, json=payload)
            if resp.status_code >= 400:
                logger.error(
                    "Local agent wrapper failed: status=%s user_id=%s body=%s",
                    resp.status_code,
                    user_id,
                    resp.text[:300],
                )
                raise RuntimeError("Agent runtime returned an error.")
            return _parse_response(resp.content)

        payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            return await asyncio.to_thread(_invoke_boto3_sync, payload_bytes, session_id)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "Unknown")
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            logger.error(
                "AgentCore InvokeAgentRuntime failed: code=%s http=%s user_id=%s msg=%s",
                code,
                status,
                user_id,
                exc.response.get("Error", {}).get("Message", "")[:300],
            )
            if status == 403 or code == "AccessDeniedException":
                raise RuntimeError(
                    "AgentCore access denied: check FastAPI role policy for "
                    "bedrock-agentcore:InvokeAgentRuntime on the runtime ARN."
                ) from exc
            if status == 409 or code == "RetryableConflictException":
                raise RuntimeError("Agent session is busy. Please retry shortly.") from exc
            if status == 424 or code == "RuntimeClientError":
                raise RuntimeError(
                    "Agent runtime returned an error. Check AgentCore CloudWatch logs."
                ) from exc
            raise
        except BotoCoreError as exc:
            logger.error("AgentCore connection/timeout error for user_id=%s: %s", user_id, exc)
            raise RuntimeError("Agent runtime timed out or was unreachable.") from exc
