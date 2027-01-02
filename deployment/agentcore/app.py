"""AgentCore Runtime entrypoint (HTTP contract on 0.0.0.0:8080).

Implements Amazon Bedrock AgentCore Runtime's container HTTP contract:
- GET  /ping        -> {"status": "Healthy"}
- POST /invocations -> runs the agent and returns {"response": "..."}

Run locally from the repo root (no Docker needed):
    python deployment/agentcore/app.py
or with a custom port (to avoid clashing with local services):
    AGENTCORE_PORT=18080 python deployment/agentcore/app.py
or via uvicorn module path:
    uvicorn deployment.agentcore.app:app --host 0.0.0.0 --port 18080

Inside Docker / AgentCore:
    python deployment/agentcore/app.py   # listens on 0.0.0.0:8080 by default
"""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

if __package__ in (None, ""):
    # Direct script execution: `python deployment/agentcore/app.py`
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from deployment.agentcore.agent_factory import run_agent
    from deployment.agentcore.settings import get_settings
else:
    from .agent_factory import run_agent
    from .settings import get_settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("agentcore.app")

app = FastAPI(title="Telegram Agent (AgentCore Runtime)")


class InvocationRequest(BaseModel):
    action: str | None = None
    messages: list[Any] | None = None
    prompt: str | None = None
    user_id: int | None = None
    conversation_id: int | None = None
    chat_id: int | None = None


class InvocationResponse(BaseModel):
    response: str


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("text") is not None:
                parts.append(str(block["text"]))
        return "\n".join(parts)
    return str(content)


def _normalize_messages(messages: list[Any] | None, prompt: str | None) -> list[tuple[str, str]]:
    normalized: list[tuple[str, str]] = []
    for item in messages or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            normalized.append((str(item[0]), _content_to_text(item[1])))
        elif isinstance(item, dict):
            role = str(item.get("role") or item.get("type") or "user")
            if role == "human":
                role = "user"
            normalized.append((role, _content_to_text(item.get("content", ""))))
        elif isinstance(item, str):
            normalized.append(("user", item))

    if not normalized and prompt and prompt.strip():
        normalized.append(("user", prompt.strip()))
    return normalized


@app.get("/ping")
async def ping() -> dict[str, str]:
    # Return Healthy (not HealthyBusy) when idle so AgentCore can reclaim idle sessions.
    return {"status": "Healthy"}


@app.post("/invocations", response_model=InvocationResponse)
async def invocations(req: InvocationRequest) -> InvocationResponse:
    if req.action == "warmup":
        # Free pre-demo warmup: starts microVM + imports without calling OpenAI.
        return InvocationResponse(response="warm")

    if req.user_id is None:
        raise HTTPException(status_code=400, detail="user_id is required")

    normalized = _normalize_messages(req.messages, req.prompt)
    if not normalized:
        raise HTTPException(status_code=400, detail="messages or prompt must be provided")

    started = time.monotonic()
    try:
        reply = await run_agent(
            messages=normalized,
            user_id=req.user_id,
            conversation_id=req.conversation_id,
            chat_id=req.chat_id,
        )
        logger.info(
            "Agent turn completed for user_id=%s in %.2fs (%d chars)",
            req.user_id,
            time.monotonic() - started,
            len(reply),
        )
        return InvocationResponse(response=reply)
    except Exception as exc:
        logger.exception("Agent invocation failed for user_id=%s", req.user_id)
        # AgentCore surfaces container 5xx as HTTP 424 RuntimeClientError to callers.
        raise HTTPException(
            status_code=500,
            detail=f"agent_failed: {type(exc).__name__}",
        ) from exc


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=get_settings().agentcore_port)
