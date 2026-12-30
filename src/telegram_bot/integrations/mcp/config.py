from telegram_bot.core.config import get_settings

settings = get_settings()


MCP_SERVERS = {

    "gmail": {
        "url": settings.gmail_mcp_url,
        "provider": "google",
    },

    "calendar": {
        "url": settings.calendar_mcp_url,
        "provider": "google",
    },

    "notion": {
        "url": settings.notion_mcp_url,
        "provider": "notion",
    },
}