from __future__ import annotations

from langchain_core.tools import StructuredTool

from .mcp_common import MCPBuildContext, load_one_server_tools


async def build_tools(ctx: MCPBuildContext) -> list[StructuredTool]:
    """Build Notion MCP tools for the authenticated user."""
    return await load_one_server_tools(ctx, server_name="notion")


def status_text(mcp_config: dict, failed: set[str]) -> str:
    mcp_servers_cfg = mcp_config.get("mcpServers") or {}

    if "notion" in failed:
        return (
            "Notion: authorized, but its MCP server is temporarily "
            "unreachable right now."
        )
    if "notion" in mcp_servers_cfg:
        return "Notion: connected and tools available."
    return "Notion: not connected. Tell the user to run /connect notion."
