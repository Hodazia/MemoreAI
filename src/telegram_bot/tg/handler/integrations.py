from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from telegram_bot.core.config import get_settings
from telegram_bot.core.database import AsyncSessionLocal
from telegram_bot.integrations.mcp.config import (
    calendar_write_granted,
    gmail_write_capabilities,
    service_scopes_granted,
)
from telegram_bot.services.auth_service import get_telegram_session
from telegram_bot.services.integration_service import (
    disconnect_user_integration,
    list_user_connections,
    normalize_integration,
    start_google_connection,
    start_notion_connection,
)

logger = logging.getLogger(__name__)
settings = get_settings()


def _usage_connect() -> str:
    return (
        "Usage:\n"
        "/connect gmail\n"
        "/connect calendar\n"
        "/connect notion"
    )


def _usage_disconnect() -> str:
    return (
        "Usage:\n"
        "/disconnect gmail\n"
        "/disconnect calendar\n"
        "/disconnect notion"
    )


async def _resolve_logged_in_user_id(update: Update) -> int | None:
    tg_user = update.effective_user
    if tg_user is None:
        return None
    async with AsyncSessionLocal() as db:
        session = await get_telegram_session(db, tg_user.id)
        return session.user_id if session else None


async def connect_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if message is None:
        return

    if not context.args:
        await message.reply_text(_usage_connect())
        return

    service = normalize_integration(context.args[0])
    if service is None:
        await message.reply_text(
            "Unsupported integration.\n\n" + _usage_connect()
        )
        return

    user_id = await _resolve_logged_in_user_id(update)
    if user_id is None:
        await message.reply_text("Please /login before connecting integrations.")
        return

    try:
        async with AsyncSessionLocal() as db:
            if service in {"gmail", "calendar"}:
                if not settings.google_client_id or not settings.google_client_secret:
                    await message.reply_text(
                        "Google OAuth is not configured on the server yet "
                        "(missing GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)."
                    )
                    return
                url = await start_google_connection(
                    db, user_id=user_id, service=service
                )
            else:
                url = await start_notion_connection(db, user_id=user_id)
    except Exception:
        logger.exception(
            "Failed to start %s OAuth flow for user_id=%s", service, user_id
        )
        await message.reply_text(
            f"Could not start {service} connection right now. Please try again."
        )
        return

    await message.reply_text(
        f"Connect your {service} account:\n\n{url}\n\n"
        "Open the link, authorize access, then return here. "
        "After connecting, just ask me in chat (e.g. 'summarize my last 5 emails' "
        "or 'create a Notion page titled Meeting Notes').",
        disable_web_page_preview=True,
    )


async def connections_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if message is None:
        return

    user_id = await _resolve_logged_in_user_id(update)
    if user_id is None:
        await message.reply_text("Please /login before viewing connections.")
        return

    async with AsyncSessionLocal() as db:
        rows = await list_user_connections(db, user_id=user_id)

    by_provider = {row.provider: row for row in rows}
    google = by_provider.get("google")
    notion = by_provider.get("notion")

    def fmt_google(service: str, service_label: str) -> str:
        if google is None:
            return f"{service_label}: not connected"
        status = google.status or "unknown"
        if status != "connected":
            return f"{service_label}: {status} (run /connect {service} to reconnect)"
        who = google.account_email or "connected account"
        if service_scopes_granted(service, google.scopes):
            can_write = (
                gmail_write_capabilities(google.scopes)["compose"]
                if service == "gmail"
                else calendar_write_granted(google.scopes)
            )
            mode = "read + write" if can_write else "read-only"
            return f"{service_label}: connected ({who}, {mode})"
        return f"{service_label}: permission not granted yet (run /connect {service})"

    def fmt_notion() -> str:
        if notion is None:
            return "Notion: not connected"
        status = notion.status or "unknown"
        who = notion.workspace_name or notion.account_email or "connected workspace"
        return f"Notion: {status} ({who})"

    lines = [
        "🔌 Your integrations",
        "",
        fmt_google("gmail", "Gmail"),
        fmt_google("calendar", "Google Calendar"),
        fmt_notion(),
        "",
        "Commands:",
        "/connect gmail | /connect calendar | /connect notion",
        "/disconnect gmail | /disconnect calendar | /disconnect notion",
    ]
    await message.reply_text("\n".join(lines))


async def disconnect_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if message is None:
        return

    if not context.args:
        await message.reply_text(_usage_disconnect())
        return

    service = normalize_integration(context.args[0])
    if service is None:
        await message.reply_text(
            "Unsupported integration.\n\n" + _usage_disconnect()
        )
        return

    user_id = await _resolve_logged_in_user_id(update)
    if user_id is None:
        await message.reply_text("Please /login before disconnecting integrations.")
        return

    async with AsyncSessionLocal() as db:
        removed = await disconnect_user_integration(
            db, user_id=user_id, integration=service
        )

    if not removed:
        await message.reply_text(f"{service.capitalize()} is not connected.")
        return

    if service in {"gmail", "calendar"}:
        await message.reply_text(
            "Disconnected Google account for this bot (Gmail & Google Calendar). "
            "Use /connect gmail or /connect calendar to reconnect."
        )
    else:
        await message.reply_text(
            "Disconnected Notion for this bot. Use /connect notion to reconnect."
        )
