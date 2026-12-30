from telegram import Update
from telegram.ext import ContextTypes

from telegram_bot.core.database import AsyncSessionLocal

from telegram_bot.services.auth_service import (
    get_telegram_session,
)

from telegram_bot.services.integration_service import (
    start_google_connection,
    start_notion_connection,
)


async def connect_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    message = update.effective_message
    telegram_user = update.effective_user

    if not message:
        return

    if not context.args:

        await message.reply_text(
            "Usage:\n"
            "/connect gmail\n"
            "/connect calendar\n"
            "/connect notion"
        )

        return

    service = context.args[0].lower()

    if service not in {
        "gmail",
        "calendar",
        "notion",
    }:

        await message.reply_text(
            "Unsupported integration."
        )

        return

    async with AsyncSessionLocal() as db:

        # Resolve the authenticated application user.
        session = await get_telegram_session(
            db,
            telegram_user.id,
        )

        if not session:

            await message.reply_text(
                "Please /login before connecting integrations."
            )

            return

        user_id = session.user_id

        if service in {"gmail", "calendar"}:

            url = await start_google_connection(
                db,
                user_id=user_id,
                service=service,
            )

        else:

            url = await start_notion_connection(
                db,
                user_id=user_id,
            )

    await message.reply_text(
        f"Connect your {service} account:\n\n"
        f"{url}\n\n"
        "Open the link, authorize access, and return here."
        ,
        disable_web_page_preview=True,
    )