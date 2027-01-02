"""Internal agent-only endpoints (authenticated by internal agent JWT, not user JWT).

Consumed by the AgentCore runtime (deployment/agentcore) so FastAPI remains the
source of truth for tenant identity, RAG retrieval, memories, OAuth tokens, and
human-in-the-loop approval persistence + Telegram delivery.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.api.internal.dependencies import get_agent_identity, require_agent_scope
from telegram_bot.core.database import get_db
from telegram_bot.integrations.mcp.config import (
    calendar_write_granted,
    gmail_write_capabilities,
    service_scopes_granted,
)
from telegram_bot.integrations.mcp.manager import build_user_mcp_config
from telegram_bot.services.approval_service import create_and_send_telegram_approval
from telegram_bot.services.integration_service import list_user_connections
from telegram_bot.services.knowledge_service import search_user_knowledge
from telegram_bot.services.memory_service import create_memory, get_memories_for_agent

router = APIRouter(prefix="/internal/agent", tags=["Internal Agent"])


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=10)


class MemoryCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=500)


class ApprovalCreateRequest(BaseModel):
    chat_id: int | None = None
    server_name: str
    url: str
    provider: str
    tool_name: str
    arguments: dict = Field(default_factory=dict)
    elicitation: dict = Field(default_factory=dict)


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
        "memories": [{"id": m.id, "content": m.content} for m in memories]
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
    return {"memory": {"id": memory.id, "content": memory.content}}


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
                "workspace_name": notion.workspace_name if notion else None,
            },
        }
    }


@router.get("/mcp/config")
async def get_mcp_config(
    identity=Depends(require_agent_scope("agent:mcp:read")),
    db: AsyncSession = Depends(get_db),
):
    """Return per-user MCP server config (fresh OAuth headers resolved by FastAPI)."""
    return await build_user_mcp_config(db, user_id=identity["user_id"])


@router.post("/approvals")
async def create_approval(
    request: ApprovalCreateRequest,
    identity=Depends(require_agent_scope("agent:approval:create")),
):
    """Create pending approval in Postgres and send its Telegram card via FastAPI bot.

    FastAPI also owns button callbacks, single-use claims, token refresh and MCP
    replay (approval_service.handle_approval_callback), so AgentCore never needs
    the bot token or direct DB access.
    """
    if request.chat_id is None:
        return {"approval_id": None, "delivered": False}

    # Lazy import: main.py creates telegram_application after including this router.
    from telegram_bot.main import telegram_application

    approval_id = await create_and_send_telegram_approval(
        bot=telegram_application.bot,
        chat_id=request.chat_id,
        user_id=identity["user_id"],
        server_name=request.server_name,
        url=request.url,
        provider=request.provider,
        tool_name=request.tool_name,
        arguments=request.arguments,
        elicitation=request.elicitation,
    )
    return {"approval_id": approval_id, "delivered": approval_id is not None}
