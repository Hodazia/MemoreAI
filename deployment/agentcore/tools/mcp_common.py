"""Shared MCP tool discovery + LangChain StructuredTool wrapping for AgentCore.

Each integration module (gmail.py, calendar.py, notion.py) delegates session and
scope-filtered tool construction here. HITL pauses (`input_required`) call FastAPI
POST /internal/agent/approvals, which persists the approval and sends the Telegram
card. FastAPI executes approved calls on callback using fresh OAuth tokens.
"""

from __future__ import annotations

import logging
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import StructuredTool, ToolException

from ..backend_client import BackendClient
from ..mcp_client import call_mcp_tool, list_remote_tools, mcp_session
from ..mcp_config import MCP_SERVER_PROVIDERS, tool_scopes_granted

logger = logging.getLogger(__name__)


@dataclass
class MCPBuildContext:
    stack: AsyncExitStack
    mcp_config: dict[str, Any]
    backend: BackendClient
    user_id: int
    chat_id: int | None = None
    failed: list[str] = field(default_factory=list)
    used_names: set[str] = field(default_factory=set)


def _mcp_error_guidance(
    server_name: str,
    tool_name: str,
    detail: str,
    *,
    is_scope: bool = False,
    is_denied: bool = False,
) -> str:
    detail_short = (detail or "Unknown MCP error").strip().replace("\n", " ")[:500]
    base = f"MCP tool '{tool_name}' on '{server_name}' failed: {detail_short}"

    if is_denied:
        base += (
            "\nHow to respond to the user: The user (or a policy) declined or "
            "cancelled the confirmation for this action. Do NOT retry this call "
            "or try alternative write tools to accomplish the same denied action. "
            "Briefly acknowledge that the action was cancelled and nothing was done."
        )
    elif is_scope and server_name in {"gmail", "calendar", "notion"}:
        base += (
            f"\nHow to respond to the user: {server_name} rejected this action "
            "because the token lacks the required OAuth scope (insufficient "
            "permission — NOT a temporary outage). Do NOT say 'try again later' "
            f"and do NOT retry. Tell the user to run /connect {server_name} to "
            "grant/re-authorize the missing permission, and once connected they "
            "can repeat their request."
        )
    elif server_name in {"gmail", "calendar", "notion"}:
        base += (
            "\nHow to respond to the user: Explain briefly what failed and never "
            "claim the action succeeded. Only ask the user to run "
            f"/connect {server_name} if the error indicates an authorization or "
            "connection problem; otherwise state the concrete reason."
        )
    return base


def _return_error_text(error: ToolException) -> str:
    return str(error)


_TOOL_DESCRIPTION_HINTS = {
    "create_draft": (
        " Creates a Gmail draft WITHOUT sending it. Use this when the user asks "
        "to write, draft, or compose an email."
    ),
    "send_message": (
        " Sends an email immediately (or sends an existing draft when draftId "
        "is provided). Use this only when the user asks to SEND. May trigger a "
        "Telegram approval card the user must confirm."
    ),
    "reply": " Sends a reply immediately within an existing Gmail thread.",
    "create_event": " Creates a calendar event (may require Telegram button approval).",
}


def _sanitize_tool_name(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", name or "mcp_tool")


def _make_mcp_tool_coroutine(
    *,
    session_ctx,
    server_name: str,
    provider: str,
    url: str,
    tool_name: str,
    user_id: int,
    backend: BackendClient,
    chat_id: int | None,
):
    async def _run_tool(**kwargs):
        try:
            result = await call_mcp_tool(session_ctx, tool_name, kwargs)
        except Exception as exc:
            raise ToolException(
                _mcp_error_guidance(server_name, tool_name, f"{type(exc).__name__}: {exc}")
            ) from exc

        status = result.get("status")
        if status == "success":
            return result.get("text") or "{}"

        if status == "input_required":
            if chat_id is not None:
                approval_id = None
                try:
                    approval_id = await backend.create_approval(
                        chat_id=chat_id,
                        server_name=server_name,
                        url=url,
                        provider=provider,
                        tool_name=tool_name,
                        arguments=kwargs,
                        elicitation=result,
                    )
                except Exception:
                    logger.exception(
                        "Failed to create approval via FastAPI for user_id=%s tool=%s.%s",
                        user_id,
                        server_name,
                        tool_name,
                    )

                if approval_id is not None:
                    logger.info(
                        "Approval %s pending for user_id=%s tool=%s.%s",
                        approval_id,
                        user_id,
                        server_name,
                        tool_name,
                    )
                    return (
                        f"APPROVAL_PENDING (approval_id={approval_id}): A Telegram approval "
                        "card with Allow/Don't allow buttons was just sent to the user in "
                        "this chat. The action has NOT been executed yet and is paused "
                        "waiting for the user's decision. Tell the user clearly what is "
                        "waiting and ask them to tap a button on the approval card above. "
                        "Do NOT say the email was sent or the action completed, and do "
                        "NOT call this tool again for the same action."
                    )
                return (
                    "APPROVAL_UNDELIVERED: This action requires confirmation, but the "
                    "approval card could not be delivered. Nothing was executed. Ask the "
                    "user to repeat their request in the Telegram bot chat."
                )

            return (
                f"APPROVAL_REQUIRED: This {server_name} action ({tool_name}) requires "
                "human confirmation before it can run. Tell the user to make this "
                "request in the Telegram bot chat so they can approve it with the "
                "confirmation buttons. Do not claim it ran."
            )

        detail = result.get("text") or "Unknown MCP error"
        logger.warning(
            "MCP tool failed (server=%s, tool=%s): %s",
            server_name,
            tool_name,
            detail[:400],
        )
        raise ToolException(
            _mcp_error_guidance(
                server_name,
                tool_name,
                detail,
                is_scope=bool(result.get("is_scope_error")),
                is_denied=bool(result.get("is_denied")),
            )
        )

    return _run_tool


async def load_one_server_tools(
    ctx: MCPBuildContext,
    *,
    server_name: str,
) -> list[StructuredTool]:
    """Connect one MCP server on ctx.stack and return scope-filtered tools.

    Failures are isolated per server: recorded in ctx.failed and return [].
    """
    servers = ctx.mcp_config.get("mcpServers") or {}
    server_config = servers.get(server_name)
    if not server_config:
        return []

    try:
        url = server_config.get("url")
        if not url:
            raise ValueError(f"MCP config for {server_name} missing url")
        headers = server_config.get("headers") or {}
        session_ctx = await ctx.stack.enter_async_context(mcp_session(url, headers=headers))

        remote_tools = await list_remote_tools(session_ctx)
        mcp_scopes = ctx.mcp_config.get("mcpScopes") or {}
        scopes = mcp_scopes.get(server_name) or []
        provider = MCP_SERVER_PROVIDERS.get(server_name, server_name)

        tools: list[StructuredTool] = []
        hidden_for_scope = 0

        for remote in remote_tools:
            raw_name = getattr(remote, "name", None) or ""
            if server_name in ("gmail", "calendar") and not tool_scopes_granted(
                server_name, raw_name, scopes
            ):
                hidden_for_scope += 1
                continue

            tool_name = _sanitize_tool_name(raw_name)
            if tool_name in ctx.used_names:
                tool_name = _sanitize_tool_name(f"{server_name}_{raw_name}")
            ctx.used_names.add(tool_name)

            schema = (
                getattr(remote, "input_schema", None)
                or getattr(remote, "inputSchema", None)
                or {"type": "object", "properties": {}}
            )
            description = (
                getattr(remote, "description", None) or raw_name
            ) + _TOOL_DESCRIPTION_HINTS.get(raw_name, "")

            coro = _make_mcp_tool_coroutine(
                session_ctx=session_ctx,
                server_name=server_name,
                provider=provider,
                url=url,
                tool_name=raw_name,
                user_id=ctx.user_id,
                backend=ctx.backend,
                chat_id=ctx.chat_id,
            )
            tools.append(
                StructuredTool(
                    name=tool_name,
                    description=description,
                    args_schema=schema,
                    coroutine=coro,
                    handle_tool_error=_return_error_text,
                )
            )

        logger.info(
            "MCP connected: %s | Tools loaded: %s | Hidden (scope not granted): %s",
            server_name,
            len(tools),
            hidden_for_scope,
        )
        return tools
    except Exception:
        logger.exception("Failed to initialize MCP server: %s", server_name)
        ctx.failed.append(server_name)
        return []
