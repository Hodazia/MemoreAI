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


# Google OAuth scope prefixes that allow accessing each Google MCP service.
GOOGLE_SERVICE_SCOPE_PREFIXES = {
    "gmail": ("https://www.googleapis.com/auth/gmail", "https://mail.google.com"),
    "calendar": ("https://www.googleapis.com/auth/calendar",),
}

_GAUTH = "https://www.googleapis.com/auth"
_GMAIL_FULL = "https://mail.google.com/"

# Exact accepted OAuth scopes per MCP tool, from Google's official Workspace MCP
# reference docs (tools/list returns tools regardless of scopes; tools/call
# enforces them). Exposing a tool only when the token has one of these scopes
# prevents predictable 403 insufficient_scope failures.
MCP_TOOL_SCOPES: dict[str, dict[str, tuple[str, ...]]] = {
    "gmail": {
        "create_draft": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.compose",
            f"{_GAUTH}/gmail.drafts",
            f"{_GAUTH}/gmail.drafts.create",
            f"{_GAUTH}/gmail.modify",
        ),
        "update_draft": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.compose",
            f"{_GAUTH}/gmail.drafts",
            f"{_GAUTH}/gmail.modify",
        ),
        "get_draft": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.compose",
            f"{_GAUTH}/gmail.readonly",
            f"{_GAUTH}/gmail.drafts",
            f"{_GAUTH}/gmail.drafts.readonly",
        ),
        "list_drafts": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.compose",
            f"{_GAUTH}/gmail.readonly",
            f"{_GAUTH}/gmail.drafts",
            f"{_GAUTH}/gmail.drafts.readonly",
        ),
        "send_message": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.compose",
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.send",
            f"{_GAUTH}/gmail.send.self",
        ),
        "reply": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.send",
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.compose",
        ),
        "forward": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.modify",
        ),
        "get_message": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.readonly",
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.readonly",
        ),
        "get_thread": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.readonly",
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.readonly",
        ),
        "search_threads": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.readonly",
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.readonly",
        ),
        "list_labels": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.labels",
            f"{_GAUTH}/gmail.labels.readonly",
            f"{_GAUTH}/gmail.metadata",
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.readonly",
        ),
        "list_filters": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.modify",
            f"{_GAUTH}/gmail.readonly",
            f"{_GAUTH}/gmail.settings.basic",
            f"{_GAUTH}/gmail.settings.filters",
            f"{_GAUTH}/gmail.settings.filters.readonly",
        ),
        "create_filter": (
            f"{_GAUTH}/gmail.settings.basic",
            f"{_GAUTH}/gmail.settings.filters",
        ),
        "create_label": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.labels",
            f"{_GAUTH}/gmail.labels.create",
            f"{_GAUTH}/gmail.modify",
        ),
        "update_label": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.labels",
            f"{_GAUTH}/gmail.modify",
        ),
        "label_message": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.modify",
            f"{_GAUTH}/gmail.modify",
        ),
        "label_thread": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.modify",
            f"{_GAUTH}/gmail.modify",
        ),
        "unlabel_message": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.modify",
            f"{_GAUTH}/gmail.modify",
        ),
        "unlabel_thread": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.modify",
            f"{_GAUTH}/gmail.modify",
        ),
        "update_message_labels": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.modify",
            f"{_GAUTH}/gmail.modify",
        ),
        "trash_message": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.delete",
            f"{_GAUTH}/gmail.modify",
        ),
        "trash_thread": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.delete",
            f"{_GAUTH}/gmail.modify",
        ),
        "untrash_message": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.delete",
            f"{_GAUTH}/gmail.modify",
        ),
        "untrash_thread": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.messages.delete",
            f"{_GAUTH}/gmail.modify",
        ),
        "mark_message_spam": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.modify",
        ),
        "mark_thread_spam": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.modify",
        ),
        "unmark_message_spam": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.modify",
        ),
        "unmark_thread_spam": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.modify",
        ),
        "apply_sensitive_message_label": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.modify",
        ),
        "apply_sensitive_thread_label": (
            _GMAIL_FULL,
            f"{_GAUTH}/gmail.messages",
            f"{_GAUTH}/gmail.modify",
        ),
    },
    "calendar": {
        "create_event": (f"{_GAUTH}/calendar", f"{_GAUTH}/calendar.events"),
        "update_event": (f"{_GAUTH}/calendar", f"{_GAUTH}/calendar.events"),
        "delete_event": (f"{_GAUTH}/calendar", f"{_GAUTH}/calendar.events"),
        "respond_to_event": (f"{_GAUTH}/calendar", f"{_GAUTH}/calendar.events"),
        "get_event": (
            f"{_GAUTH}/calendar",
            f"{_GAUTH}/calendar.events",
            f"{_GAUTH}/calendar.events.readonly",
            f"{_GAUTH}/calendar.readonly",
        ),
        "list_events": (
            f"{_GAUTH}/calendar",
            f"{_GAUTH}/calendar.events",
            f"{_GAUTH}/calendar.events.readonly",
            f"{_GAUTH}/calendar.readonly",
        ),
        "search_events": (
            f"{_GAUTH}/calendar",
            f"{_GAUTH}/calendar.events",
            f"{_GAUTH}/calendar.events.readonly",
            f"{_GAUTH}/calendar.readonly",
        ),
        "list_calendars": (
            f"{_GAUTH}/calendar",
            f"{_GAUTH}/calendar.readonly",
            f"{_GAUTH}/calendar.calendarlist",
            f"{_GAUTH}/calendar.calendarlist.readonly",
        ),
        "suggest_time": (
            f"{_GAUTH}/calendar",
            f"{_GAUTH}/calendar.readonly",
            f"{_GAUTH}/calendar.events",
            f"{_GAUTH}/calendar.events.freebusy",
            f"{_GAUTH}/calendar.freebusy",
        ),
    },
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


def tool_scopes_granted(service: str, tool_name: str, scopes: list | None) -> bool:
    """Return True if granted OAuth scopes satisfy this specific MCP tool."""
    required = (MCP_TOOL_SCOPES.get(service) or {}).get(tool_name)
    if required is None:
        # Notion scopes are managed inside Notion; unknown Google tools fall
        # back to having any scope for that service.
        return service_scopes_granted(service, scopes)
    return bool(set(scopes or []).intersection(required))


def has_any_scope(scopes: list | None, accepted: tuple[str, ...]) -> bool:
    return bool(set(scopes or []).intersection(accepted))


def gmail_write_capabilities(scopes: list | None) -> dict[str, bool]:
    return {
        "compose": has_any_scope(
            scopes,
            (
                f"{_GAUTH}/gmail.compose",
                f"{_GAUTH}/gmail.drafts",
                f"{_GAUTH}/gmail.drafts.create",
                f"{_GAUTH}/gmail.modify",
                _GMAIL_FULL,
            ),
        ),
        "send": has_any_scope(
            scopes,
            (
                f"{_GAUTH}/gmail.compose",
                f"{_GAUTH}/gmail.modify",
                f"{_GAUTH}/gmail.send",
                f"{_GAUTH}/gmail.send.self",
                _GMAIL_FULL,
            ),
        ),
        "modify": has_any_scope(scopes, (f"{_GAUTH}/gmail.modify", _GMAIL_FULL)),
    }


def calendar_write_granted(scopes: list | None) -> bool:
    return has_any_scope(
        scopes, (f"{_GAUTH}/calendar.events", f"{_GAUTH}/calendar")
    )
