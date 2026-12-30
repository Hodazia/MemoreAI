import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.models.document import Document
from telegram_bot.rag.storage import (
    delete_document as delete_s3_document,
)
from telegram_bot.rag.ingestion import (
    delete_document_vectors,
)

logger = logging.getLogger(__name__)

async def get_user_documents(
    db: AsyncSession,
    user_id: int,
    limit: int = 20,
):

    result = await db.execute(
        select(Document)
        .where(
            Document.user_id == user_id,
            Document.status != "deleted",
        )
        .order_by(
            Document.created_at.desc()
        )
        .limit(limit)
    )

    return result.scalars().all()


async def delete_user_document(
    db: AsyncSession,
    *,
    user_id: int,
    document_id: int,
):

    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
        )
    )

    document = result.scalar_one_or_none()

    if not document:
        raise ValueError(
            "Document not found."
        )

    # Mark deletion in progress.
    previous_status = document.status
    document.status = "deleting"

    await db.commit()

    try:

        # 1. Remove document embeddings (skip if never indexed).
        if document.chunks_count or previous_status == "indexed":
            await delete_document_vectors(
                user_id=user_id,
                document_id=document.id,
            )

        # 2. Remove original S3 document.
        await delete_s3_document(
            s3_key=document.s3_key,
        )

        # 3. Remove document metadata.
        await db.delete(document)
        await db.commit()
        return True

    except Exception:

        logger.exception(
            "Document deletion failed: user_id=%s document_id=%s",
            user_id,
            document_id,
        )

        # The "deleting" status was committed before external calls, so a plain
        # rollback() cannot undo it. Restore the previous status explicitly.
        await db.rollback()
        document = await db.get(Document, document_id)
        if document is not None:
            document.status = previous_status
            await db.commit()
        raise