from __future__ import annotations

import httpx
from langchain.tools import tool

from telegram_bot.core.config import get_settings
from telegram_bot.services.agent_token_service import create_agent_internal_token


def build_internal_api_tools(*, user_id: int, conversation_id: int | None = None):
    """Build tools that call FastAPI internal agent endpoints using an internal JWT."""
    settings = get_settings()
    base_url = settings.backend_base_url.rstrip("/")

    def _headers() -> dict[str, str]:
        token = create_agent_internal_token(
            user_id=user_id,
            conversation_id=conversation_id,
        )
        return {"Authorization": f"Bearer {token}"}

    async def _request(method: str, path: str, **kwargs):
        timeout = httpx.Timeout(20.0, connect=5.0)
        async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as client:
            response = await client.request(method, path, headers=_headers(), **kwargs)
        if response.status_code >= 400:
            detail = response.text[:500]
            return f"Internal API error ({response.status_code}): {detail}"
        return response.json()

    @tool
    async def search_knowledge_base(query: str, top_k: int = 5) -> str:
        """Search the authenticated user's knowledge base through the internal FastAPI API.
        Use for questions about the user's uploaded documents or saved knowledge."""
        data = await _request(
            "POST",
            "/internal/agent/knowledge/search",
            json={"query": query, "top_k": max(1, min(top_k, 10))},
        )
        if isinstance(data, str):
            return data
        results = data.get("results", [])
        if not results:
            return "No relevant information was found in your knowledge base."
        parts = []
        for i, item in enumerate(results, start=1):
            source = (item.get("metadata") or {}).get("source", "Unknown")
            parts.append(
                f"Result {i}\nSource: {source}\nContent: {item.get('content', '')}"
            )
        return "\n\n".join(parts)

    @tool
    async def list_saved_memories(limit: int = 10) -> str:
        """List the user's saved long-term memories through the internal FastAPI API."""
        data = await _request("GET", "/internal/agent/memories", params={"limit": limit})
        if isinstance(data, str):
            return data
        memories = data.get("memories", [])
        if not memories:
            return "No saved memories found."
        return "\n".join(f"- [{m['id']}] {m['content']}" for m in memories)

    @tool
    async def save_memory(content: str) -> str:
        """Save a durable user preference or fact through the internal FastAPI API.
        Only use when the user explicitly asked to remember something."""
        data = await _request("POST", "/internal/agent/memories", json={"content": content})
        if isinstance(data, str):
            return data
        memory = data.get("memory", {})
        return f"Saved memory [{memory.get('id')}]: {memory.get('content', content)}"

    @tool
    async def get_connected_integrations() -> str:
        """Check which integrations (gmail, calendar, notion) are connected for the user via internal API."""
        data = await _request("GET", "/internal/agent/integrations")
        if isinstance(data, str):
            return data
        return str(data.get("integrations", data))

    return [search_knowledge_base, list_saved_memories, save_memory, get_connected_integrations]
