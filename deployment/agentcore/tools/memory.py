from __future__ import annotations

import logging

from langchain.tools import tool

from ..backend_client import BackendClient

logger = logging.getLogger(__name__)


def build_memory_tools(backend: BackendClient):
    @tool
    async def list_saved_memories(limit: int = 10) -> str:
        """List the user's saved long-term memories from FastAPI."""
        try:
            memories = await backend.list_memories(limit=max(1, min(limit, 20)))
        except Exception:
            logger.exception("List memories via FastAPI failed for user_id=%s", backend.user_id)
            return "Could not load saved memories right now."
        if not memories:
            return "No saved memories found."
        return "\n".join(f"- [{m.get('id')}] {m.get('content', '')}" for m in memories)

    @tool
    async def save_memory(content: str) -> str:
        """Save a durable user preference or fact through FastAPI.
        Only use when the user explicitly asked to remember something."""
        content = (content or "").strip()
        if not content:
            return "Memory content cannot be empty."
        try:
            memory = await backend.create_memory(content=content[:500])
        except Exception:
            logger.exception("Save memory via FastAPI failed for user_id=%s", backend.user_id)
            return "Could not save memory right now."
        return f"Saved memory [{memory.get('id')}]: {memory.get('content', content)}"

    return [list_saved_memories, save_memory]
