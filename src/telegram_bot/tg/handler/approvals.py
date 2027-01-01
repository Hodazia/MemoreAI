from telegram import Update
from telegram.ext import ContextTypes

from telegram_bot.services.approval_service import handle_approval_callback


async def approval_callback_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Handle inline-button presses on MCP approval cards."""
    await handle_approval_callback(update, context)
