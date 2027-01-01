import logging

from telegram.ext import (
    Application,
    ContextTypes,
    CallbackQueryHandler,
    CommandHandler,
    ConversationHandler,
    MessageHandler,
    filters,
)

from telegram_bot.core.config import get_settings
from telegram_bot.services.approval_service import CALLBACK_PATTERN
from telegram_bot.tg.handler.approvals import approval_callback_handler
from telegram_bot.tg.document_handlers import (
    delete_document_handler,
    document_upload_handler,
    documents_handler,
)
from telegram_bot.tg.handler.integrations import (
    connect_handler,
    connections_handler,
    disconnect_handler,
)
from telegram_bot.tg.handlers import (
    LOGIN_PASSWORD,
    LOGIN_USERNAME,
    REGISTER_PASSWORD,
    REGISTER_USERNAME,
    cancel_handler,
    help_handler,
    login_password,
    login_start,
    login_username,
    logout_handler,
    message_handler,
    register_password,
    register_start,
    register_username,
    start_handler,
)
from telegram_bot.tg.memory_handlers import (
    forget_cancel_handler,
    forget_confirm_handler,
    forget_handler,
    memory_edit_handler,
    memory_handler,
    remember_handler,
)
from telegram_bot.tg.observability_commands import (
    ai_alerts,
    ai_cost,
    ai_failures,
    ai_health,
    ai_help,
    ai_latency,
    ai_models,
    ai_monitor,
    ai_report,
    ai_stats,
    ai_trace,
)

settings = get_settings()

logger = logging.getLogger(__name__)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Catch-all for unhandled handler exceptions so users aren't left silent."""
    logger.error(
        "Unhandled exception while processing update",
        exc_info=context.error,
    )
    message = getattr(update, "effective_message", None)
    if message is not None:
        try:
            await message.reply_text(
                "Sorry, something went wrong while processing your request. "
                "Please try again."
            )
        except Exception:
            logger.exception("Failed to send error message to user")


def create_telegram_application() -> Application:
    builder = Application.builder().token(settings.telegram_bot_token)
    # Webhook mode receives updates via FastAPI into update_queue, so PTB's
    # Updater is not needed. In polling mode (empty WEBHOOK_BASE_URL) keep it.
    if settings.webhook_base_url and settings.webhook_base_url.strip():
        builder = builder.updater(None)

    application = builder.build()

    # Shared conversation fallbacks so users can always escape or switch flow.
    conversation_fallbacks = [
        CommandHandler("cancel", cancel_handler),
        CommandHandler("start", start_handler),
        CommandHandler("help", help_handler),
    ]

    registration_handler = ConversationHandler(
        entry_points=[CommandHandler("register", register_start)],
        states={
            REGISTER_USERNAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    register_username,
                )
            ],
            REGISTER_PASSWORD: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    register_password,
                )
            ],
        },
        fallbacks=conversation_fallbacks
        + [
            CommandHandler("login", login_start),
            CommandHandler("logout", logout_handler),
        ],
    )

    login_handler = ConversationHandler(
        entry_points=[CommandHandler("login", login_start)],
        states={
            LOGIN_USERNAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    login_username,
                )
            ],
            LOGIN_PASSWORD: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    login_password,
                )
            ],
        },
        fallbacks=conversation_fallbacks
        + [
            CommandHandler("register", register_start),
            CommandHandler("logout", logout_handler),
        ],
    )

    application.add_handler(registration_handler)
    application.add_handler(login_handler)

    application.add_handler(CommandHandler("start", start_handler))
    application.add_handler(CommandHandler("help", help_handler))
    application.add_handler(CommandHandler("cancel", cancel_handler))
    application.add_handler(CommandHandler("logout", logout_handler))

    application.add_handler(CommandHandler("documents", documents_handler))
    application.add_handler(CommandHandler("delete_doc", delete_document_handler))
    application.add_handler(
        MessageHandler(filters.Document.ALL, document_upload_handler)
    )

    application.add_handler(CommandHandler("remember", remember_handler))
    application.add_handler(CommandHandler("memory", memory_handler))
    application.add_handler(CommandHandler("memory_edit", memory_edit_handler))
    application.add_handler(CommandHandler("forget", forget_handler))
    application.add_handler(CommandHandler("forget_confirm", forget_confirm_handler))
    application.add_handler(CommandHandler("forget_cancel", forget_cancel_handler))

    observability_handlers = [
        ("ai_help", ai_help),
        ("ai_health", ai_health),
        ("ai_stats", ai_stats),
        ("ai_cost", ai_cost),
        ("ai_failures", ai_failures),
        ("ai_latency", ai_latency),
        ("ai_models", ai_models),
        ("ai_trace", ai_trace),
        ("ai_report", ai_report),
        ("ai_alerts", ai_alerts),
        ("ai_monitor", ai_monitor),
    ]
    for command, callback in observability_handlers:
        application.add_handler(CommandHandler(command, callback))

    # Inline-button approval cards (Gmail/Calendar/Notion human-in-the-loop).
    application.add_handler(
        CallbackQueryHandler(approval_callback_handler, pattern=CALLBACK_PATTERN)
    )

    # Catch-all text handler LAST.
    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            message_handler,
        )
    )

    # MCP/OAuth integration handlers
    application.add_handler(CommandHandler("connect", connect_handler))
    application.add_handler(CommandHandler("connections", connections_handler))
    application.add_handler(CommandHandler("disconnect", disconnect_handler))

    application.add_error_handler(error_handler)

    return application
