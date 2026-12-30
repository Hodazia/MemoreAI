
import logging

from pathlib import Path
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession
from telegram_bot.core.config import get_settings
from telegram_bot.models.document import Document
from telegram_bot.rag.storage import (
    upload_document,
)
from telegram_bot.rag.ingestion import (
    ingest_document,
)


logger = logging.getLogger(__name__)
settings = get_settings()
MAX_FILE_SIZE = 10 * 1024 * 1024
SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".txt",
    ".text",
    ".csv",
    ".md",
}


async def save_and_index_document(
    db: AsyncSession,
    *,
    user_id: int,
    original_filename: str,
    file_size: int,
    downloaded_path: str,
    content_type: str | None = None,
):

    original_filename = Path(
        original_filename
    ).name

    extension = Path(
        original_filename
    ).suffix.lower()

    # 1. Validate extension.
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            "Supported formats: PDF, DOCX, TXT, CSV, MD."
        )

    # 2. Validate file size.
    if file_size <= 0 or file_size > MAX_FILE_SIZE:
        raise ValueError(
            "File size must be between 1 byte and 10 MB."
        )

    # 3. Generate a unique storage name.
    stored_filename = (
        f"{uuid4().hex}{extension}"
    )

    # 4. Build tenant-specific S3 key.
    s3_key = (
        f"users/{user_id}/documents/"
        f"{stored_filename}"
    )

    # 5. Upload original document to S3.
    await upload_document(
        local_path=downloaded_path,
        s3_key=s3_key,
        content_type=content_type,
    )

    document = Document(
        user_id=user_id,
        original_filename=original_filename[:255],
        stored_filename=stored_filename,
        s3_key=s3_key,
        s3_bucket=settings.s3_document_bucket,
        file_type=extension.lstrip("."),
        content_type=content_type,
        file_size=file_size,
        status="processing",
    )

    try:

        # 6. Save document metadata in PostgreSQL.
        db.add(document)
        await db.commit()
        await db.refresh(document)

    except Exception:

        await db.rollback()

        # Compensate for an uploaded object whose
        # database record could not be persisted.
        from telegram_bot.rag.storage import delete_document

        try:
            await delete_document(s3_key=s3_key)
        except Exception:
            logger.exception(
                "Orphaned S3 object cleanup failed: %s",
                s3_key,
            )

        raise

    try:

        # 7. Index the S3 document in Pinecone.
        result = await ingest_document(
            document_id=document.id,
            user_id=user_id,
            s3_key=document.s3_key,
            original_filename=document.original_filename,
        )

        # 8. Update indexing status.
        document.status = "indexed"
        document.chunks_count = result["chunks_created"]
        document.error_message = None

        await db.commit()
        await db.refresh(document)
        return document, result

    except Exception as exc:

        logger.exception(
            "Document indexing failed: user_id=%s document_id=%s",
            user_id,
            document.id,
        )

        document.status = "failed"
        document.error_message = str(exc)[:2000]

        await db.commit()
        raise
