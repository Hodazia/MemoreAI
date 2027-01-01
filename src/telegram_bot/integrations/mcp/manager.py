import logging

from telegram_bot.integrations.mcp.config import (
    MCP_SERVERS,
    service_scopes_granted,
)
from telegram_bot.integrations.mcp.connections import get_connection

logger = logging.getLogger(__name__)


async def build_user_mcp_config(db, *, user_id: int) -> dict:
    """Build MCP server config for one authenticated user.

    Only connected integrations with a usable access token AND the required
    OAuth scopes for that specific service are included (e.g. a Gmail-only
    Google token must not expose Calendar MCP tools).

    Metadata keys outside `mcpServers`:
    - `google_scopes`: the user's Google OAuth scopes (or None if not connected)
    - `mcpScopes`: mapping of service name -> granted OAuth scopes, used to
      filter individual MCP tools by their required OAuth scopes.
    """
    server_config: dict = {
        "mcpServers": {},
        "mcpScopes": {},
        "google_scopes": None,
    }
    connections: dict[str, dict | None] = {}

    for service, config in MCP_SERVERS.items():
        provider = config["provider"]
        if provider not in connections:
            try:
                connections[provider] = await get_connection(
                    db, user_id=user_id, provider=provider
                )
            except Exception:
                logger.exception(
                    "Failed to resolve OAuth connection for provider=%s user_id=%s",
                    provider,
                    user_id,
                )
                connections[provider] = None

        connection = connections[provider]
        scopes = (connection or {}).get("scopes") or []
        if provider == "google":
            server_config["google_scopes"] = (
                list(scopes) if connection else None
            )

        access_token = (connection or {}).get("access_token")
        if not access_token:
            continue

        if not service_scopes_granted(service, scopes):
            logger.info(
                "Skipping MCP server %s for user_id=%s: required OAuth scopes not granted",
                service,
                user_id,
            )
            continue

        server_config["mcpServers"][service] = {
            "url": config["url"],
            "transport": "http",
            "headers": {"Authorization": f"Bearer {access_token}"},
        }
        server_config["mcpScopes"][service] = list(scopes)

    return server_config
