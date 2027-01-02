from __future__ import annotations

from langchain_core.tools import StructuredTool

from ..mcp_config import gmail_write_capabilities
from .mcp_common import MCPBuildContext, load_one_server_tools


async def build_tools(ctx: MCPBuildContext) -> list[StructuredTool]:
    """Build scope-filtered Gmail MCP tools for the authenticated user."""
    return await load_one_server_tools(ctx, server_name="gmail")


def status_text(mcp_config: dict, failed: set[str]) -> str:
    mcp_servers_cfg = mcp_config.get("mcpServers") or {}
    mcp_scopes = mcp_config.get("mcpScopes") or {}
    google_scopes = mcp_config.get("google_scopes")

    if "gmail" in failed:
        return (
            "Gmail: authorized, but its MCP server is temporarily "
            "unreachable. Tell the user Gmail is temporarily unavailable."
        )
    if "gmail" in mcp_servers_cfg:
        gw = gmail_write_capabilities(mcp_scopes.get("gmail"))
        caps = ["read/search emails"]
        if gw["compose"]:
            caps.append("create/update drafts")
        if gw["send"]:
            caps.append("send/reply emails")
        if gw["modify"]:
            caps.append("forward/label/trash emails")
        line = "Gmail: connected — available actions: " + ", ".join(caps) + "."
        if not gw["compose"]:
            line += (
                " WRITE/DRAFT PERMISSION NOT GRANTED (read-only scope only). "
                "If the user asks to write, draft, or send an email, do NOT "
                "try unavailable tools — tell them to run /connect gmail "
                "and approve Gmail write permission so drafts/sending work."
            )
        else:
            line += (
                " Use create_draft when the user asks to write/draft an "
                "email (it does not send). Use send_message/reply only when "
                "the user asks to send. Sending may return APPROVAL_PENDING: "
                "that means a button approval card was sent in Telegram and "
                "nothing is sent until the user approves it."
            )
        return line
    if google_scopes is not None:
        return (
            "Gmail: NOT authorized — Google account is connected but Gmail "
            "scope was not granted. Tell the user to run /connect gmail."
        )
    return "Gmail: not connected. Tell the user to run /connect gmail."
