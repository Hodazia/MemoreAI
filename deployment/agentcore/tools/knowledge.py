from __future__ import annotations

import logging

from langchain.tools import tool

from ..backend_client import BackendClient

logger = logging.getLogger(__name__)


def build_knowledge_tools(backend: BackendClient):
    @tool
    async def search_my_documents(query: str) -> str:
        """Search the authenticated user's uploaded documents
        for information relevant to a question.
        Use this tool when the user asks about:
        - Their uploaded files.
        - Their personal knowledge base.
        - Information contained in their documents.
        - Previously uploaded research or reports.

        This tool searches only the authenticated user's data (via FastAPI RAG).
        """
        try:
            results = await backend.search_knowledge(query=query, top_k=4)
        except Exception:
            logger.exception("Knowledge search via FastAPI failed for user_id=%s", backend.user_id)
            return "Document search is temporarily unavailable right now. Please try again later."

        if not results:
            return "No relevant information was found in your documents."

        formatted_results = []
        for index, item in enumerate(results, start=1):
            metadata = item.get("metadata") or {}
            source = metadata.get("source", metadata.get("filename", "Unknown document"))
            formatted_results.append(
                f"Document result {index}\n"
                f"Source: {source}\n"
                f"Content: {item.get('content', '')}"
            )

        return "\n\n".join(formatted_results)

    return [search_my_documents]
