from pathlib import Path
from tempfile import TemporaryDirectory

from telegram import Update
from telegram.ext import ContextTypes

from telegram_bot.core.database import AsyncSessionLocal
from telegram_bot.services.auth_service import get_telegram_session
from telegram_bot.services.document_upload_service import save_and_index_document, MAX_FILE_SIZE, SUPPORTED_EXTENSIONS

async def document_upload_handler(
    update:Update,
    context:ContextTypes.DEFAULT_TYPE,
):
    message = update.effective_message
    telegram_user = update.effective_user

    if message is None or message.document is None:
        return

    tg_document = message.document
    filename = (
        tg_document.file_name or "uploaded_file"
    )

    extension = Path(filename).suffix.lower()

    if extension not in SUPPORTED_EXTENSIONS:
        await message.reply_text(
            "Unsupported document format."
        )
        return

    if (
        tg_document.file_size is None
        or tg_document.file_size <= 0
        or tg_document.file_size > MAX_FILE_SIZE
    ):
        await message.reply_text(
            "Maximum file size is 10 MB."
        )
        return

    async with AsyncSessionLocal() as db:

        session = await get_telegram_session(
            db,
            telegram_user.id,
        )

        if not session:
            await message.reply_text(
                "Please /login before uploading documents."
            )
            return

        user_id = session.user_id

    await message.reply_text(
        "📄 Document received. Uploading and indexing..."
    )

    try:

        with TemporaryDirectory() as temp_dir:

            temporary_path = (
                Path(temp_dir) / f"upload{extension}"
            )

            telegram_file = await context.bot.get_file(
                tg_document.file_id
            )

            await telegram_file.download_to_drive(
                custom_path=str(temporary_path)
            )

            async with AsyncSessionLocal() as db:

                document, result = (
                    await save_and_index_document(
                        db,
                        user_id=user_id,
                        original_filename=filename,
                        file_size=tg_document.file_size,
                        downloaded_path=str(temporary_path),
                        content_type=tg_document.mime_type,
                    )
                )

        await message.reply_text(
            "✅ Document successfully indexed!\n\n"
            f"Name: {document.original_filename}\n"
            f"Document ID: {document.id}\n"
            f"Chunks: {result['chunks_created']}\n\n"
            "You can now ask questions about this document."
        )

    except ValueError as exc:

        await message.reply_text(str(exc))

    except Exception:

        await message.reply_text(
            "Document upload or indexing failed. "
            "Please try again later."
        )
