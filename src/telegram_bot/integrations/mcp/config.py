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


# Google OAuth scopes that allow accessing each Google MCP service.
GOOGLE_SERVICE_SCOPE_PREFIXES = {
    "gmail": ("https://www.googleapis.com/auth/gmail", "https://mail.google.com/"),
    "calendar": ("https://www.googleapis.com/auth/calendar",),
}


def service_scopes_granted(service: str, scopes: list | None) -> bool:
    """Return True if the granted OAuth scopes allow using this MCP service."""
    if service == "notion":
        return True
    prefixes = GOOGLE_SERVICE_SCOPE_PREFIXES.get(service)
    if not prefixes:
        return False
    granted = set(scopes or [])
    return any(scope.startswith(prefixes) for scope in granted)