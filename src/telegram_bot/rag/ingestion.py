'''
it will download the original document from s3
extract the text
split it into chunks
attach tenant and document metadata
store vectors in the appropriate pinecone namespace
update the document status in neon db


'''


import asyncio
import logging

from pathlib import Path
from tempfile import TemporaryDirectory
from telegram_bot.integrations.pinecone.client import (
    get_pinecone_index,
)

from telegram_bot.rag.storage import (
    download_document,
)

from telegram_bot.rag.loaders import (
    extract_documents,
)

from telegram_bot.rag.chunking import (
    split_documents,
)

from telegram_bot.integrations.pinecone.client import (
    get_vector_store,
)


logger = logging.getLogger(__name__)


async def ingest_document(
    *,
    document_id: int,
    user_id: int,
    s3_key: str,
    original_filename: str | None = None,
):

    namespace = f"user-{user_id}"

    with TemporaryDirectory() as temp_dir:

        file_path = str(
            Path(temp_dir) / "document"
        )

        # Preserve original extension in temporary filename.
        extension = Path(s3_key).suffix

        file_path = file_path + extension

        # 1. Download original file from S3.
        await download_document(
            s3_key=s3_key,
            destination=file_path,
        )

        # 2. Extract document content.
        documents = await extract_documents(
            file_path
        )

        # 3. Split into chunks.
        chunks = split_documents(
            documents
        )

        if not chunks:
            raise ValueError(
                "No chunks were generated."
            )

        # 4. Attach tenant metadata.
        display_source = original_filename or Path(s3_key).name
        for index, chunk in enumerate(chunks):

            chunk.metadata.update({
                "user_id": str(user_id),
                "document_id": str(document_id),
                "chunk_index": index,
                "source": display_source,
            })

        # 5. Generate unique vector IDs.
        vector_ids = [
            f"doc-{document_id}-chunk-{index}"
            for index in range(len(chunks))
        ]

        # 6. Store embeddings in Pinecone.
        vector_store = get_vector_store()

        await vector_store.aadd_documents(
            documents=chunks,
            ids=vector_ids,
            namespace=namespace,
        )

        logger.info(
            "Document indexed successfully: "
            "user_id=%s document_id=%s chunks=%s",
            user_id,
            document_id,
            len(chunks),
        )

        return {
            "document_id": document_id,
            "user_id": user_id,
            "chunks_created": len(chunks),
            "namespace": namespace,
        }



async def delete_document_vectors(
    *,
    user_id: int,
    document_id: int,
):

    index = get_pinecone_index()
    namespace = f"user-{user_id}"

    try:
        await asyncio.to_thread(
            index.delete,
            namespace=namespace,
            filter={
                "document_id": str(document_id),
            },
        )
    except Exception as exc:
        # Deleting from a namespace that has no vectors yet (or never existed)
        # is a no-op, not a failed deletion.
        message = str(exc).lower()
        if "namespace" in message and (
            "not found" in message or "does not exist" in message
        ) or "namespacenotfound" in message.replace("_", "").replace(" ", ""):
            logger.info(
                "Namespace %s empty/missing during vector delete; skipping.",
                namespace,
            )
            return
        raise