
from langchain_core.documents import Document as LCDocument

from telegram_bot.integrations.pinecone.client import (
    get_vector_store,
)

async def retrieve_user_knowledge(
    *,
    user_id: int,
    query: str,
    k: int = 4,
    document_id: int | None = None,
) -> list[LCDocument]:

    if not query.strip():
        return []

    if not 1 <= k <= 20:
        raise ValueError(
            "k must be between 1 and 20."
        )

    # Never accept namespace from the LLM.
    namespace = f"user-{user_id}"

    vector_store = get_vector_store()

    search_kwargs = {
        "query": query,
        "k": k,
        "namespace": namespace,
    }

    # Optional document-level restriction.
    if document_id is not None:

        search_kwargs["filter"] = {
            "document_id": str(document_id),
        }

    results = await vector_store.asimilarity_search(
        **search_kwargs
    )

    return results


async def format_retrieved_context(
    documents: list[LCDocument],
) -> str:

    if not documents:
        return "No relevant information was found."

    context_parts = []

    for index, document in enumerate(
        documents,
        start=1,
    ):

        metadata = document.metadata
        source = metadata.get(
            "source",
            "Unknown document",
        )
        document_id = metadata.get(
            "document_id",
            "Unknown",
        )
        page = metadata.get(
            "page",
            None,
        )
        context_parts.append(
            f"""
                Source {index}
                Document ID: {document_id}
                Filename: {source}
                Page: {page}

                Content:
                {document.page_content}
                """
        )
    return "\n\n".join(context_parts)
