"""MCP session wrapper that preserves server error details and supports
stateless human-in-the-loop form elicitation (Google Workspace `/mcp/v1`).

Why not rely on MCPAdapter / default MCP transport alone?
1. `mcp` SDK's StreamableHTTPTransport discards a non-2xx body unless it is a
   JSON-RPC `error` object. Google returns HTTP 403 with a JSON-RPC `result`
   body (`isError: true`, `"Request had insufficient authentication scopes."`),
   so callers otherwise only see `MCPError -32603: Server returned an error
   response`. A custom httpx response hook captures the real status, body, and
   `WWW-Authenticate` header before the SDK consumes/discards them.
2. Google's `/mcp/v1` returns `InputRequiredResult` (`resultType: "input_required"`)
   for actions requiring user confirmation. Calling `session.call_tool(...,
   allow_input_required=True)` returns that object directly instead of driving
   `interrupt()` (which would need a LangGraph checkpointer and would let the
   model answer the prompt itself). The caller can then ask the real human via
   Telegram buttons and replay with `requestState` + `inputResponses`.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx2
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from mcp import types

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2026-07-28"
CLIENT_INFO = {"name": "telegram-ai-agent", "version": "1.0.0"}
MAX_TOOL_RESULT_CHARS = 24000


def strip_markdown(text: str) -> str:
    """Minimal markdown cleanup for plain-text Telegram display."""
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text or "")
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"__(.*?)__", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    return text.strip()


def extract_decision_options(
    requested_schema: dict[str, Any],
) -> tuple[str | None, str, list[dict[str, str]]]:
    """Extracts (field_key, question_title, [{value, label}]) from form schema."""
    properties = (requested_schema or {}).get("properties", {})
    first_entry = next(iter(properties.items()), None)
    if first_entry is None:
        return None, "Confirm this action?", []

    field_key, field_schema = first_entry
    question_title = field_schema.get("title", "Confirm this action?")

    if "enum" in field_schema:
        enum_values = field_schema.get("enum") or []
        enum_names = field_schema.get("enumNames") or []
        options = [
            {
                "value": str(val),
                "label": str(enum_names[idx]) if idx < len(enum_names) else str(val),
            }
            for idx, val in enumerate(enum_values)
        ]
    elif "oneOf" in field_schema:
        options = [
            {
                "value": str(item.get("const")),
                "label": str(item.get("title", item.get("const"))),
            }
            for item in field_schema["oneOf"]
        ]
    else:
        options = []

    return field_key, question_title, options


def is_denied_text(text: str) -> bool:
    low = (text or "").lower()
    return any(
        token in low
        for token in (
            "userdeniedaction",
            "declined the confirmation",
            "user denied",
            "action canceled",
            "action cancelled",
        )
    )


def is_scope_text(text: str) -> bool:
    low = (text or "").lower()
    return (
        "insufficient authentication scopes" in low
        or "insufficient_scope" in low
        or "insufficient permission" in low
        or "insufficientpermissions" in low
        or ("scope" in low and "403" in low)
    )


def _to_plain_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(by_alias=True, exclude_none=True)
    return {}


def _extract_content_text(content: Any) -> str:
    if not content:
        return ""
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
            continue
        btype = getattr(block, "type", None)
        if isinstance(block, dict):
            btype = block.get("type")
            text = block.get("text")
            if text:
                parts.append(str(text))
                continue
            parts.append(json.dumps(block, ensure_ascii=False, default=str))
            continue
        text = getattr(block, "text", None)
        if text is not None and (btype in (None, "text")):
            parts.append(str(text))
        else:
            dumped = _to_plain_dict(block)
            parts.append(
                json.dumps(dumped or str(block), ensure_ascii=False, default=str)
            )
    return "\n".join(p for p in parts if p).strip()


def _parse_www_auth(www_auth: str | None) -> tuple[str | None, list[str]]:
    if not www_auth:
        return None, []
    err_match = re.search(r'error="([^"]+)"', www_auth)
    err_code = err_match.group(1) if err_match else None
    scope_match = re.search(r'scope="([^"]+)"', www_auth)
    scopes: list[str] = []
    if scope_match:
        scopes = [
            s.replace("https://www.googleapis.com/auth/", "")
            for s in scope_match.group(1).split()
            if s
        ]
    return err_code, scopes


def _detail_from_http_errors(
    entries: list[dict[str, Any]], exc: Exception
) -> tuple[str, bool, bool, int | None]:
    """Build (detail_text, is_scope_error, is_denied, http_status) from captures."""
    call_entries = [e for e in entries if e.get("method") in (None, "tools/call")]
    if call_entries:
        last = call_entries[-1]
        status = last.get("status")
        www_auth = last.get("www_auth")
        www_err, www_scopes = _parse_www_auth(www_auth)
        body_text = ""
        body = last.get("body") or ""
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            result = parsed.get("result")
            if isinstance(result, dict):
                body_text = _extract_content_text(result.get("content"))
            err_obj = parsed.get("error")
            if isinstance(err_obj, dict) and not body_text:
                msg = str(err_obj.get("message") or "")
                data = err_obj.get("data")
                if data and str(data) not in msg:
                    data_str = (
                        data
                        if isinstance(data, str)
                        else json.dumps(data, ensure_ascii=False)
                    )
                    body_text = f"{msg}: {data_str[:300]}"
                else:
                    body_text = msg
        if not body_text:
            body_text = body[:300] if body else f"HTTP {status}"

        is_scope = (
            www_err == "insufficient_scope"
            or is_scope_text(body_text)
            or (status == 403 and "scope" in body_text.lower())
        )
        detail = body_text
        if is_scope and www_scopes:
            short_scopes = ", ".join(s for s in www_scopes if "mail.google.com" not in s)[:250]
            if short_scopes:
                detail += f" (accepted scopes: {short_scopes})"
        elif www_err == "invalid_token":
            detail = f"Access token was rejected (invalid/expired token): {body_text}"
        elif status and status >= 400 and f"{status}" not in detail:
            detail = f"HTTP {status}: {detail}"

        return (
            detail,
            is_scope,
            is_denied_text(body_text),
            status,
        )

    # Fallback when transport failed without an HTTP >=400 JSON response.
    msg = getattr(exc, "message", None) or str(exc)
    if getattr(exc, "data", None) and "Server returned an error response" in msg:
        msg = f"{msg} ({str(exc.data)[:200]})"
    if msg in ("", "Server returned an error response"):
        msg = f"{type(exc).__name__}: MCP server did not return an error detail"
    return msg, is_scope_text(msg), is_denied_text(msg), None


@dataclass
class MCPSession:
    session: Any  # mcp.client.session.ClientSession
    url: str
    is_google: bool = False
    http_errors: list[dict[str, Any]] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def base_meta(self) -> dict[str, Any]:
        proto = getattr(self.session, "protocol_version", None) or PROTOCOL_VERSION
        meta: dict[str, Any] = {
            "io.modelcontextprotocol/protocolVersion": proto,
            "io.modelcontextprotocol/clientInfo": dict(CLIENT_INFO),
        }
        if self.is_google:
            meta["io.modelcontextprotocol/clientCapabilities"] = {
                "elicitation": {"form": {}}
            }
        return meta


async def _fail_closed_elicitation_handler(*args: Any, **kwargs: Any) -> dict[str, str]:
    """Never auto-approve if FastMCP's own callback path is ever triggered."""
    return {"action": "decline"}


@asynccontextmanager
async def mcp_session(
    url: str,
    headers: dict[str, str] | None = None,
    *,
    timeout: float = 45.0,
) -> AsyncIterator[MCPSession]:
    http_errors: list[dict[str, Any]] = []

    async def capture_error_response(response) -> None:
        if response.status_code < 400:
            return
        if getattr(response.request, "method", "POST") != "POST":
            return
        method = None
        try:
            req_json = json.loads(response.request.content)
            if isinstance(req_json, dict):
                method = req_json.get("method")
        except Exception:
            method = None
        body = await response.aread()
        http_errors.append(
            {
                "method": method,
                "status": response.status_code,
                "www_auth": response.headers.get("www-authenticate"),
                "body": body.decode("utf-8", errors="replace")[:4000],
            }
        )

    def httpx_client_factory(**kwargs: Any):
        kwargs.setdefault("timeout", httpx2.Timeout(timeout, read=300.0))
        hooks = dict(kwargs.pop("event_hooks", None) or {})
        response_hooks = list(hooks.get("response") or [])
        response_hooks.append(capture_error_response)
        hooks["response"] = response_hooks
        kwargs["event_hooks"] = hooks
        return httpx2.AsyncClient(**kwargs)

    transport = StreamableHttpTransport(
        url,
        headers=headers or {},
        httpx_client_factory=httpx_client_factory,
    )
    client = Client(
        transport,
        timeout=timeout,
        elicitation_handler=_fail_closed_elicitation_handler,
    )
    async with client:
        wrapped = MCPSession(
            session=client.session,
            url=url,
            is_google=("googleapis.com" in url),
            http_errors=http_errors,
        )
        yield wrapped


async def list_remote_tools(session_ctx: MCPSession) -> list[Any]:
    async with session_ctx.lock:
        result = await session_ctx.session.list_tools()
    return list(getattr(result, "tools", result) or [])


async def call_mcp_tool(
    session_ctx: MCPSession,
    tool_name: str,
    arguments: dict[str, Any] | None,
    *,
    request_state: str | None = None,
    input_responses: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one MCP `tools/call`, returning a normalized result dict.

    Never raises for tool/protocol failures; returns a dict with `status` in
    {"success", "error", "input_required"}.
    """
    meta = session_ctx.base_meta()
    async with session_ctx.lock:
        session_ctx.http_errors.clear()
        try:
            res = await session_ctx.session.call_tool(
                tool_name,
                arguments or {},
                read_timeout_seconds=60.0,
                meta=meta,
                input_responses=input_responses,
                request_state=request_state,
                allow_input_required=True,
            )
        except Exception as exc:
            detail, is_scope, is_denied, http_status = _detail_from_http_errors(
                session_ctx.http_errors, exc
            )
            logger.warning(
                "MCP tools/call failed (url=%s, tool=%s, status=%s): %s",
                session_ctx.url,
                tool_name,
                http_status,
                detail[:500],
            )
            return {
                "status": "error",
                "text": detail,
                "is_scope_error": is_scope,
                "is_denied": is_denied,
                "http_status": http_status,
            }

    result_type = getattr(res, "result_type", None)
    if isinstance(res, types.InputRequiredResult) or result_type == "input_required":
        request_state_val = getattr(res, "request_state", None)
        input_requests = getattr(res, "input_requests", None) or {}
        if isinstance(input_requests, dict):
            for req_key, raw_req in input_requests.items():
                req = _to_plain_dict(raw_req)
                params = _to_plain_dict(req.get("params"))
                if (
                    req.get("method") == "elicitation/create"
                    and params.get("mode") == "form"
                ):
                    message = strip_markdown(params.get("message", "Confirm this action."))
                    schema = params.get("requestedSchema") or params.get("requested_schema") or {}
                    field_key, question_title, options = extract_decision_options(schema)
                    if not field_key or not options:
                        return {
                            "status": "error",
                            "text": "Server requested an unsupported approval form. Action was NOT executed.",
                            "is_scope_error": False,
                            "is_denied": False,
                        }
                    return {
                        "status": "input_required",
                        "request_state": request_state_val,
                        "request_key": req_key,
                        "decision_field": field_key,
                        "question_title": strip_markdown(question_title),
                        "message": message,
                        "options": options,
                    }

        return {
            "status": "error",
            "text": "Server requested an unsupported interactive prompt. Action was NOT executed.",
            "is_scope_error": False,
            "is_denied": False,
        }

    text = _extract_content_text(getattr(res, "content", None))
    structured = getattr(res, "structured_content", None)
    if not text and structured is not None:
        text = json.dumps(structured, ensure_ascii=False, indent=2)
    if not text:
        text = "{}"
    if len(text) > MAX_TOOL_RESULT_CHARS:
        text = text[:MAX_TOOL_RESULT_CHARS] + "\n...[result truncated for length]..."

    is_error = bool(getattr(res, "is_error", False))
    if is_error:
        logger.warning(
            "MCP tool returned isError=true (url=%s, tool=%s): %s",
            session_ctx.url,
            tool_name,
            text[:400],
        )
        return {
            "status": "error",
            "text": text,
            "is_scope_error": is_scope_text(text),
            "is_denied": is_denied_text(text),
        }

    return {"status": "success", "text": text}


def deep_copy_args(arguments: dict[str, Any] | None) -> dict[str, Any]:
    return copy.deepcopy(arguments or {})
