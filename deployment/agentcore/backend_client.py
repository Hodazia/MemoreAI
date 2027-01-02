from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import httpx
import jwt

from .settings import get_settings

logger = logging.getLogger(__name__)

AGENT_SCOPES = [
    "agent:memory:read",
    "agent:memory:write",
    "agent:knowledge:search",
    "agent:approval:create",
    "agent:integration:read",
    "agent:mcp:read",
]


class BackendAPIError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(f"FastAPI internal API error ({status_code}): {detail[:300]}")
        self.status_code = status_code
        self.detail = detail


def create_internal_agent_token(*, user_id: int, conversation_id: int | None = None) -> str:
    settings = get_settings()
    if not settings.agent_internal_jwt_secret:
        raise RuntimeError("AGENT_INTERNAL_JWT_SECRET is not configured on the agent runtime.")

    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "conversation_id": conversation_id,
        "iss": settings.agent_internal_jwt_issuer,
        "aud": settings.agent_internal_jwt_audience,
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "jti": str(uuid4()),
        "scope": list(AGENT_SCOPES),
    }
    return jwt.encode(payload, settings.agent_internal_jwt_secret, algorithm="HS256")


class BackendClient:
    """Async HTTP client for FastAPI's internal agent endpoints.

    Authenticates every call with a fresh short-lived internal agent JWT whose
    `sub` is the authenticated user_id. Reuses one httpx.AsyncClient per agent turn.
    """

    def __init__(self, *, user_id: int, conversation_id: int | None = None):
        self.user_id = user_id
        self.conversation_id = conversation_id
        settings = get_settings()
        self._base_url = settings.backend_base_url
        self._timeout = httpx.Timeout(settings.backend_timeout_seconds, connect=5.0)
        self._client = httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout)

    async def __aenter__(self) -> "BackendClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        token = create_internal_agent_token(
            user_id=self.user_id,
            conversation_id=self.conversation_id,
        )
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "ngrok-skip-browser-warning": "true",
        }

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = await self._client.request(method, path, headers=self._headers(), **kwargs)
        if resp.status_code >= 400:
            raise BackendAPIError(resp.status_code, resp.text)
        if not resp.content:
            return {}
        return resp.json()

    async def health(self) -> dict:
        return await self._request("GET", "/internal/agent/health")

    async def search_knowledge(self, query: str, top_k: int = 4) -> list[dict]:
        data = await self._request(
            "POST",
            "/internal/agent/knowledge/search",
            json={"query": query, "top_k": max(1, min(top_k, 10))},
        )
        return (data or {}).get("results", [])

    async def list_memories(self, limit: int = 10) -> list[dict]:
        data = await self._request("GET", "/internal/agent/memories", params={"limit": limit})
        return (data or {}).get("memories", [])

    async def create_memory(self, content: str) -> dict:
        data = await self._request("POST", "/internal/agent/memories", json={"content": content})
        return (data or {}).get("memory", {})

    async def get_integrations(self) -> dict:
        data = await self._request("GET", "/internal/agent/integrations")
        return (data or {}).get("integrations", {})

    async def get_mcp_config(self) -> dict:
        data = await self._request("GET", "/internal/agent/mcp/config")
        if not isinstance(data, dict):
            return {"mcpServers": {}, "mcpScopes": {}, "google_scopes": None}
        return {
            "mcpServers": data.get("mcpServers") or {},
            "mcpScopes": data.get("mcpScopes") or {},
            "google_scopes": data.get("google_scopes"),
        }

    async def create_approval(
        self,
        *,
        chat_id: int,
        server_name: str,
        url: str,
        provider: str,
        tool_name: str,
        arguments: dict[str, Any],
        elicitation: dict[str, Any],
    ) -> int | None:
        data = await self._request(
            "POST",
            "/internal/agent/approvals",
            json={
                "chat_id": chat_id,
                "server_name": server_name,
                "url": url,
                "provider": provider,
                "tool_name": tool_name,
                "arguments": arguments,
                "elicitation": elicitation,
            },
        )
        approval_id = (data or {}).get("approval_id")
        return int(approval_id) if approval_id is not None else None
