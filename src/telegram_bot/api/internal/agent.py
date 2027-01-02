from fastapi import APIRouter, Depends

from telegram_bot.api.internal.dependencies import (
    get_agent_identity, require_agent_scope
)
from pydantic import BaseModel, Field

from telegram_bot.services.knowledge_service import search_user_knowledge
from telegram_bot.services.memory_service import get_memory
from sqlalchemy.ext.asyncio import AsyncSession


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=10)

router = APIRouter(
    prefix="/internal/agent",
    tags=["Internal Agent"],
)


@router.get("/health")
async def agent_health(
    identity=Depends(get_agent_identity),
):

    return {
        "status": "ok",
        "service": "telegram-backend",
        "authenticated_user": identity["user_id"],
    }


@router.post("/knowledge/search")
async def search_knowledge(
    request: KnowledgeSearchRequest,
    identity=Depends(
        require_agent_scope("agent:knowledge:search")
    ),
):

    user_id = identity["user_id"]

    results = await search_user_knowledge(
        user_id=user_id,
        query=request.query,
        top_k=request.top_k,
    )

    return {
        "results": [
            {
                "content": result.page_content,
                "metadata": result.metadata,
            }
            for result in results
        ]
    }

@router.get("/memories")
async def get_memories(
    identity=Depends(
        require_agent_scope("agent:memory:read")
    ),
):
    user_id = identity["user_id"]

    async with AsyncSessionLocal() as db:
        memories = await get_memory(
            db,
            user_id=user_id,
            limit=10,
        )

    return {
        "memories": [
            {"content": item.content}
            for item in memories
        ]
    }