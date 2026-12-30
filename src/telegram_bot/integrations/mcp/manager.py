
from telegram_bot.integrations.mcp.config import MCP_SERVERS
from telegram_bot.integrations.mcp.connections import get_connection


async def build_user_mcp_config(
    db,
    *,
    user_id: int,
):
    """
    Build MCP configuration for one authenticated user.

    Google OAuth is shared by Gmail and Calendar.
    Notion has its own OAuth connection.
    """

    server_config = {
        "mcpServers": {}
    }

    # Avoid fetching the same Google connection twice.
    connections = {}

    for service, config in MCP_SERVERS.items():

        provider = config["provider"]

        if provider not in connections:

            connections[provider] = await get_connection(
                db,
                user_id=user_id,
                provider=provider,
            )

        connection = connections[provider]

        if not connection:
            continue

        server_config["mcpServers"][service] = {
            "url": config["url"],
            "transport": "http",
            "headers": {
                "Authorization": (
                    f"Bearer {connection['access_token']}"
                )
            },
        }

    return server_config
