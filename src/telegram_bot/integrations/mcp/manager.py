import logging

from telegram_bot.integrations.mcp.config import MCP_SERVERS
from telegram_bot.integrations.mcp.connections import get_connection

logger = logging.getLogger(__name__)


async def build_user_mcp_config(db, *, user_id: int) -> dict:
    """Build MCP server config for one authenticated user.

    Only connected integrations with a usable access token are included.
    Failures are isolated per provider so one broken integration does not
    block the rest of the agent.
    """
    server_config: dict = {"mcpServers": {}}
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
        access_token = (connection or {}).get("access_token")
        if not access_token:
            continue

        server_config["mcpServers"][service] = {
            "url": config["url"],
            "transport": "http",
            "headers": {"Authorization": f"Bearer {access_token}"},
        }

    return server_config
