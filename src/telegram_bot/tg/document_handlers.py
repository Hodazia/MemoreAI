import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from telegram import Update
from telegram.ext import ContextTypes

from telegram_bot.core.database import AsyncSessionLocal
from telegram_bot.services.auth_service import get_telegram_session
from telegram_bot.services.document_service import (
    delete_user_document,
    get_user_documents,
)
from telegram_bot.services.document_upload_service import (
    MAX_FILE_SIZE,
    SUPPORTED_EXTENSIONS,
    save_and_index_document,
)

logger = logging.getLogger(__name__)


async def document_upload_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    message = update.effective_message
    telegram_user = update.effective_user

    if message is None or telegram_user is None or message.document is None:
        return

    tg_document = message.document
    filename = Path(tg_document.file_name or "uploaded_file").name
    extension = Path(filename).suffix.lower()

    if extension not in SUPPORTED_EXTENSIONS:
        await message.reply_text(
            "Unsupported document format. Supported: PDF, DOCX, TXT, CSV, MD."
        )
        return

    if tg_document.file_size is not None and tg_document.file_size > MAX_FILE_SIZE:
        await message.reply_text("Maximum file size is 10 MB.")
        return

    async with AsyncSessionLocal() as db:
        session = await get_telegram_session(db, telegram_user.id)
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
            temporary_path = Path(temp_dir) / f"upload{extension}"

            telegram_file = await context.bot.get_file(
                tg_document.file_id
            )
            await telegram_file.download_to_drive(
                custom_path=str(temporary_path)
            )

            actual_size = (
                tg_document.file_size
                or temporary_path.stat().st_size
            )

            async with AsyncSessionLocal() as db:
                document, result = await save_and_index_document(
                    db,
                    user_id=user_id,
                    original_filename=filename,
                    file_size=actual_size,
                    downloaded_path=str(temporary_path),
                    content_type=tg_document.mime_type,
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
        logger.exception(
            "Document upload/indexing failed for user_id=%s",
            user_id,
        )
        await message.reply_text(
            "Document upload or indexing failed. "
            "Please try again later."
        )


async def documents_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    message = update.effective_message
    telegram_user = update.effective_user

    if message is None or telegram_user is None:
        return

    async with AsyncSessionLocal() as db:
        session = await get_telegram_session(db, telegram_user.id)
        if not session:
            await message.reply_text(
                "Please /login to see your documents."
            )
            return

        documents = await get_user_documents(db, session.user_id)

    if not documents:
        await message.reply_text(
            "You haven't uploaded any documents yet. "
            "Send me a PDF, DOCX, TXT, CSV, or MD file to get started."
        )
        return

    lines = ["📚 Your documents:\n"]
    for document in documents:
        lines.append(
            f"#{document.id} — {document.original_filename}\n"
            f"Status: {document.status} | Chunks: {document.chunks_count}\n"
        )
    lines.append("Delete with /delete_doc <ID>.")

    await message.reply_text("\n\n".join(lines))


async def delete_document_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    message = update.effective_message
    telegram_user = update.effective_user

    if message is None or telegram_user is None:
        return

    args = context.args or []
    if len(args) != 1 or not args[0].isdigit():
        await message.reply_text("Usage: /delete_doc <document_id>")
        return

    async with AsyncSessionLocal() as db:
        session = await get_telegram_session(db, telegram_user.id)
        if not session:
            await message.reply_text("Please /login first.")
            return

        try:
            await delete_user_document(
                db,
                user_id=session.user_id,
                document_id=int(args[0]),
            )
        except ValueError as exc:
            await message.reply_text(str(exc))
            return
        except Exception:
            logger.exception("Failed to delete document %s", args[0])
            await message.reply_text(
                "Couldn't delete that document right now. Please try again."
            )
            return

    await message.reply_text(f"🗑️ Document {args[0]} deleted.")
