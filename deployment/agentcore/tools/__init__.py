from __future__ import annotations

import logging

from langchain.tools import tool

from ..backend_client import BackendClient
from .knowledge import build_knowledge_tools
from .memory import build_memory_tools
from .web import build_web_tools

logger = logging.getLogger(__name__)


def build_base_tools(backend: BackendClient) -> list:
    """Non-MCP tools backed by FastAPI internal APIs plus public web tools."""
    @tool
    async def get_connected_integrations() -> str:
        """Check which integrations (Gmail, Google Calendar, Notion) are connected for the user."""
        try:
            data = await backend.get_integrations()
        except Exception:
            logger.exception("Get integrations via FastAPI failed for user_id=%s", backend.user_id)
            return "Could not check integration status right now."
        return str(data)

    return [
        *build_knowledge_tools(backend),
        *build_memory_tools(backend),
        get_connected_integrations,
        *build_web_tools(),
    ]


__all__ = ["build_base_tools", "build_knowledge_tools", "build_memory_tools", "build_web_tools"]
