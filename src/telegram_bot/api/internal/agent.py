from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.api.internal.dependencies import get_agent_identity, require_agent_scope
from telegram_bot.core.database import get_db
from telegram_bot.services.knowledge_service import search_user_knowledge
from telegram_bot.services.memory_service import create_memory, get_memories_for_agent
from telegram_bot.services.integration_service import list_user_connections
from telegram_bot.integrations.mcp.config import calendar_write_granted, gmail_write_capabilities, service_scopes_granted


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=10)


class MemoryCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=500)


router = APIRouter(
    prefix="/internal/agent",
    tags=["Internal Agent"],
)


@router.get("/health")
async def agent_health(identity=Depends(get_agent_identity)):
    return {
        "status": "ok",
        "service": "telegram-backend",
        "authenticated_user": identity["user_id"],
    }


@router.post("/knowledge/search")
async def search_knowledge(
    request: KnowledgeSearchRequest,
    identity=Depends(require_agent_scope("agent:knowledge:search")),
):
    results = await search_user_knowledge(
        user_id=identity["user_id"],
        query=request.query,
        k=request.top_k,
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
async def list_memories(
    limit: int = 10,
    identity=Depends(require_agent_scope("agent:memory:read")),
    db: AsyncSession = Depends(get_db),
):
    memories = await get_memories_for_agent(
        db,
        user_id=identity["user_id"],
        limit=max(1, min(limit, 20)),
    )
    return {
        "memories": [
            {
                "id": memory.id,
                "content": memory.content,
            }
            for memory in memories
        ]
    }


@router.post("/memories")
async def add_memory(
    request: MemoryCreateRequest,
    identity=Depends(require_agent_scope("agent:memory:write")),
    db: AsyncSession = Depends(get_db),
):
    memory = await create_memory(
        db,
        user_id=identity["user_id"],
        content=request.content,
    )
    await db.commit()
    await db.refresh(memory)
    return {
        "memory": {
            "id": memory.id,
            "content": memory.content,
        }
    }


@router.get("/integrations")
async def list_integrations(
    identity=Depends(require_agent_scope("agent:integration:read")),
    db: AsyncSession = Depends(get_db),
):
    rows = await list_user_connections(db, user_id=identity["user_id"])
    by_provider = {row.provider: row for row in rows}
    google = by_provider.get("google")
    notion = by_provider.get("notion")

    def google_status(service: str) -> dict:
        if google is None or (google.status or "") != "connected":
            return {"connected": False}
        scopes = google.scopes or []
        granted = service_scopes_granted(service, scopes)
        can_write = (
            gmail_write_capabilities(scopes)["compose"]
            if service == "gmail"
            else calendar_write_granted(scopes)
        )
        return {
            "connected": True,
            "granted": granted,
            "account_email": google.account_email,
            "write_access": bool(granted and can_write),
        }

    return {
        "integrations": {
            "gmail": google_status("gmail"),
            "calendar": google_status("calendar"),
            "notion": {
                "connected": notion is not None and (notion.status or "") == "connected",
                "workspace_name": getattr(notion, "workspace_name", None) if notion else None,
            },
        }
    }
