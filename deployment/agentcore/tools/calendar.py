from __future__ import annotations

from langchain_core.tools import StructuredTool

from ..mcp_config import calendar_write_granted
from .mcp_common import MCPBuildContext, load_one_server_tools


async def build_tools(ctx: MCPBuildContext) -> list[StructuredTool]:
    """Build scope-filtered Google Calendar MCP tools for the authenticated user."""
    return await load_one_server_tools(ctx, server_name="calendar")


def status_text(mcp_config: dict, failed: set[str]) -> str:
    mcp_servers_cfg = mcp_config.get("mcpServers") or {}
    mcp_scopes = mcp_config.get("mcpScopes") or {}
    google_scopes = mcp_config.get("google_scopes")

    if "calendar" in failed:
        return (
            "Google Calendar: authorized, but its MCP server is temporarily "
            "unreachable. Tell the user Calendar is temporarily unavailable."
        )
    if "calendar" in mcp_servers_cfg:
        can_write = calendar_write_granted(mcp_scopes.get("calendar"))
        line = "Google Calendar: connected — read/list/search events and calendars available."
        if can_write:
            line += (
                " Creating/updating/deleting events and RSVPs are available "
                "(may prompt a Telegram approval card for user confirmation)."
            )
        else:
            line += (
                " WRITE PERMISSION NOT GRANTED (read-only scope only). If the "
                "user asks to create, edit, delete, or RSVP to events, tell "
                "them to run /connect calendar and approve Calendar write "
                "permission (do NOT say try again later)."
            )
        return line
    if google_scopes is not None:
        return (
            "Google Calendar: NOT authorized yet — the user's Google account "
            "is connected, but Calendar OAuth permission was not granted. "
            "Tell the user to run /connect calendar and approve Calendar "
            "access, then ask their question again. Do NOT say this is a "
            "temporary server error."
        )
    return "Google Calendar: not connected. Tell the user to run /connect calendar."
