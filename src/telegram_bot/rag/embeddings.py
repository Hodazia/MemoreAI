from telegram_bot.integrations.pinecone.client import (
    get_embeddings,
)


async def embed_query(text: str):
    embeddings = get_embeddings()
    return await embeddings.aembed_query(text)


async def embed_documents(texts: list[str]):
    embeddings = get_embeddings()
    return await embeddings.aembed_documents(
        texts
    )