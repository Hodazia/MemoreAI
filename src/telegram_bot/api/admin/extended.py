from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import (
    APIRouter, Depends, HTTPException, Query
)

from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.api.dependencies import get_admin_user
from telegram_bot.core.database import get_db

from telegram_bot.models.document import Document
from telegram_bot.models.user import User
from telegram_bot.models.conversation import Conversation
from telegram_bot.models.message import Message
from telegram_bot.models.agents_trace import AgentTrace
from telegram_bot.models.llm_event import LLMEvent
from telegram_bot.models.observability import ObservabilityAlert
from telegram_bot.services.observability.metrics_service import (
    infer_provider,
    trace_latency_expr,
    trace_latency_ms,
)

router = APIRouter(
    prefix="/admin",
    tags=["Admin Control Plane"]
)


class UserStatusUpdate(BaseModel):
    is_active: bool


def pagination_params(page: int, page_size: int):
    offset = (page - 1) * page_size
    return offset, page_size


def paginated_response(items, total, page, page_size):
    return {
        "items": items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": (total + page_size - 1) // page_size,
        },
    }


def _serialize_trace(trace: AgentTrace) -> dict:
    error_type = None
    if trace.error_message and ":" in trace.error_message:
        error_type = trace.error_message.split(":", 1)[0].strip()[:100]
    return {
        "id": str(trace.id),
        "request_id": trace.request_id,
        "user_id": trace.user_id,
        "status": trace.status,
        "started_at": trace.started_at,
        "finished_at": trace.completed_at,
        "completed_at": trace.completed_at,
        "latency_ms": trace_latency_ms(trace),
        "error_type": error_type,
        "error_message": trace.error_message,
    }


@router.get("/dashboard")
async def admin_dashboard(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    now = datetime.now(timezone.utc)
    last_24_hours = now - timedelta(hours=24)

    users = await db.scalar(
        select(func.count(User.id))
    )

    active_users = await db.scalar(
        select(func.count(User.id))
        .where(User.is_active.is_(True))
    )

    conversations = await db.scalar(
        select(func.count(Conversation.id))
    )

    messages = await db.scalar(
        select(func.count(Message.id))
    )

    documents = await db.scalar(
        select(func.count(Document.id))
    )

    failed_documents = await db.scalar(
        select(func.count(Document.id))
        .where(Document.status == "failed")
    )

    traces = await db.scalar(
        select(func.count(AgentTrace.id))
        .where(AgentTrace.started_at >= last_24_hours)
    )

    failed_traces = await db.scalar(
        select(func.count(AgentTrace.id))
        .where(
            AgentTrace.started_at >= last_24_hours,
            AgentTrace.status.in_(["failed", "error", "failure"]),
        )
    )

    return {
        "generated_at": now,
        "users": {
            "total": users or 0,
            "active": active_users or 0,
        },
        "conversations": conversations or 0,
        "messages": messages or 0,
        "documents": {
            "total": documents or 0,
            "failed": failed_documents or 0,
        },
        "ai": {
            "traces_last_24_hours": traces or 0,
            "failed_traces_last_24_hours": failed_traces or 0,
        },
    }


@router.get("/users")
async def admin_list_users(
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    query = select(User)

    if search:
        query = query.where(
            User.username.ilike(f"%{search}%")
        )

    total = await db.scalar(
        select(func.count()).select_from(query.subquery())
    )

    offset, limit = pagination_params(page, page_size)

    result = await db.execute(
        query
        .order_by(User.created_at.desc())
        .offset(offset)
        .limit(limit)
    )

    users = result.scalars().all()

    items = [
        {
            "id": user.id,
            "username": user.username,
            "is_admin": user.is_admin,
            "is_active": user.is_active,
            "created_at": user.created_at,
        }
        for user in users
    ]

    return paginated_response(
        items, total or 0, page, page_size
    )


@router.get("/users/{user_id}")
async def admin_get_user(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    user = await db.get(User, user_id)

    if user is None:
        raise HTTPException(404, "User not found")

    conversations = await db.scalar(
        select(func.count(Conversation.id))
        .where(Conversation.user_id == user_id)
    )

    messages = await db.scalar(
        select(func.count(Message.id))
        .join(
            Conversation,
            Message.conversation_id == Conversation.id
        )
        .where(Conversation.user_id == user_id)
    )

    documents = await db.scalar(
        select(func.count(Document.id))
        .where(Document.user_id == user_id)
    )

    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "is_admin": user.is_admin,
            "is_active": user.is_active,
            "created_at": user.created_at,
        },
        "usage": {
            "conversations": conversations or 0,
            "messages": messages or 0,
            "documents": documents or 0,
        },
    }


@router.patch("/users/{user_id}/status")
async def admin_update_user_status(
    user_id: int,
    payload: UserStatusUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    user = await db.get(User, user_id)

    if user is None:
        raise HTTPException(404, "User not found")

    if user.id == admin.id and not payload.is_active:
        raise HTTPException(
            400,
            "You cannot deactivate your own admin account."
        )

    user.is_active = payload.is_active

    await db.commit()
    await db.refresh(user)

    return {
        "message": "User status updated",
        "user_id": user.id,
        "is_active": user.is_active,
    }


@router.get("/documents")
async def admin_list_documents(
    user_id: Optional[int] = None,
    document_status: Optional[str] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    """Get documents across all users (admin only)."""
    query = select(Document)

    if user_id is not None:
        query = query.where(Document.user_id == user_id)

    if document_status:
        query = query.where(Document.status == document_status)

    if search:
        query = query.where(
            Document.original_filename.ilike(f"%{search}%")
        )

    total = await db.scalar(
        select(func.count()).select_from(query.subquery())
    )

    offset, limit = pagination_params(page, page_size)

    result = await db.execute(
        query
        .order_by(Document.created_at.desc())
        .offset(offset)
        .limit(limit)
    )

    documents = result.scalars().all()

    items = [
        {
            "id": document.id,
            "user_id": document.user_id,
            "filename": document.original_filename,
            "file_type": document.file_type,
            "file_size": document.file_size,
            "status": document.status,
            "chunks_count": document.chunks_count,
            "error_message": document.error_message,
            "created_at": document.created_at,
            "updated_at": document.updated_at,
        }
        for document in documents
    ]

    return paginated_response(
        items, total or 0, page, page_size
    )


# NOTE: /documents/stats MUST be registered before /documents/{document_id}
# so FastAPI does not try to parse "stats" as an integer document_id.
@router.get("/documents/stats")
async def admin_document_stats(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    result = await db.execute(
        select(
            Document.status,
            func.count(Document.id).label("count"),
            func.sum(Document.file_size).label("total_size"),
        )
        .group_by(Document.status)
    )

    return {
        "items": [
            {
                "status": row.status,
                "count": row.count,
                "total_size_bytes": row.total_size or 0,
            }
            for row in result.all()
        ]
    }


@router.get("/documents/{document_id}")
async def admin_get_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    document = await db.get(Document, document_id)

    if document is None:
        raise HTTPException(404, "Document not found")

    return {
        "id": document.id,
        "user_id": document.user_id,
        "original_filename": document.original_filename,
        "file_type": document.file_type,
        "file_size": document.file_size,
        "chunks_count": document.chunks_count,
        "s3_bucket": document.s3_bucket,
        "status": document.status,
        "error_message": document.error_message,
        "created_at": document.created_at,
        "updated_at": document.updated_at,
    }


@router.get("/knowledge/overview")
async def admin_knowledge_overview(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    result = await db.execute(
        select(
            Document.status,
            func.count(Document.id).label("count"),
            func.count(func.distinct(Document.user_id)).label("users"),
        )
        .group_by(Document.status)
    )

    rows = result.all()

    total_documents = sum(row.count for row in rows)

    return {
        "total_documents": total_documents,
        "indexed_documents": sum(
            row.count for row in rows
            if row.status == "indexed"
        ),
        "failed_documents": sum(
            row.count for row in rows
            if row.status == "failed"
        ),
        "processing_documents": sum(
            row.count for row in rows
            if row.status == "processing"
        ),
        "status_breakdown": [
            {
                "status": row.status,
                "documents": row.count,
                "users": row.users,
            }
            for row in rows
        ],
        "vector_database": "Pinecone",
        "note": (
            "Document counts come from SQL metadata. "
            "They are not a direct count of Pinecone vectors."
        ),
    }


@router.get("/knowledge/users/{user_id}")
async def admin_user_knowledge(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    user = await db.get(User, user_id)

    if user is None:
        raise HTTPException(404, "User not found")

    result = await db.execute(
        select(Document)
        .where(Document.user_id == user_id)
        .order_by(Document.created_at.desc())
    )

    documents = result.scalars().all()

    return {
        "user_id": user_id,
        "pinecone_namespace": f"user-{user_id}",
        "documents": [
            {
                "id": doc.id,
                "filename": doc.original_filename,
                "status": doc.status,
                "file_type": doc.file_type,
                "created_at": doc.created_at,
            }
            for doc in documents
        ],
    }


@router.get("/observability/overview")
async def admin_observability_overview(
    hours: int = Query(24, ge=1, le=720),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)

    trace_result = await db.execute(
        select(
            func.count(AgentTrace.id),
            func.sum(
                case(
                    (AgentTrace.status.in_(["failed", "error", "failure"]), 1),
                    else_=0,
                )
            ),
            func.avg(trace_latency_expr()),
        )
        .where(AgentTrace.started_at >= since)
    )

    total_traces, failed_traces, average_latency = (
        trace_result.one()
    )

    llm_result = await db.execute(
        select(
            func.count(LLMEvent.id),
            func.sum(LLMEvent.input_tokens),
            func.sum(LLMEvent.output_tokens),
            func.sum(LLMEvent.estimated_cost),
        )
        .select_from(LLMEvent)
        .join(AgentTrace, LLMEvent.trace_id == AgentTrace.id)
        .where(AgentTrace.started_at >= since)
    )

    calls, input_tokens, output_tokens, total_cost = (
        llm_result.one()
    )

    return {
        "window_hours": hours,
        "generated_at": datetime.now(timezone.utc),
        "traces": {
            "total": total_traces or 0,
            "failed": int(failed_traces or 0),
            "error_rate_percent": (
                (failed_traces or 0) / total_traces * 100
                if total_traces else None
            ),
            "average_latency_ms": (
                float(average_latency)
                if average_latency is not None else None
            ),
        },
        "llm": {
            "calls": calls or 0,
            "input_tokens": int(input_tokens or 0),
            "output_tokens": int(output_tokens or 0),
            "estimated_cost_usd": (
                float(total_cost)
                if total_cost is not None else None
            ),
        },
        "scope": "all_users",
    }


@router.get("/observability/users/{user_id}")
async def admin_user_observability(
    user_id: int,
    hours: int = Query(24, ge=1, le=720),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    user = await db.get(User, user_id)

    if user is None:
        raise HTTPException(404, "User not found")

    since = datetime.now(timezone.utc) - timedelta(hours=hours)

    trace_result = await db.execute(
        select(
            func.count(AgentTrace.id),
            func.avg(trace_latency_expr()),
        )
        .where(
            AgentTrace.user_id == user_id,
            AgentTrace.started_at >= since,
        )
    )

    trace_count, avg_latency = trace_result.one()

    llm_result = await db.execute(
        select(
            func.count(LLMEvent.id),
            func.sum(LLMEvent.input_tokens),
            func.sum(LLMEvent.output_tokens),
            func.sum(LLMEvent.estimated_cost),
        )
        .select_from(LLMEvent)
        .join(AgentTrace, LLMEvent.trace_id == AgentTrace.id)
        .where(
            AgentTrace.user_id == user_id,
            AgentTrace.started_at >= since,
        )
    )

    calls, input_tokens, output_tokens, cost = llm_result.one()

    return {
        "user_id": user_id,
        "window_hours": hours,
        "traces": trace_count or 0,
        "average_latency_ms": (
            float(avg_latency) if avg_latency is not None else None
        ),
        "llm": {
            "calls": calls or 0,
            "input_tokens": int(input_tokens or 0),
            "output_tokens": int(output_tokens or 0),
            "estimated_cost_usd": (
                float(cost) if cost is not None else None
            ),
        },
    }


@router.get("/observability/traces")
async def admin_list_traces(
    user_id: Optional[int] = None,
    trace_status: Optional[str] = None,
    hours: int = Query(24, ge=1, le=720),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)

    query = select(AgentTrace).where(
        AgentTrace.started_at >= since
    )

    if user_id is not None:
        query = query.where(AgentTrace.user_id == user_id)

    if trace_status:
        query = query.where(AgentTrace.status == trace_status)

    total = await db.scalar(
        select(func.count()).select_from(query.subquery())
    )

    offset, limit = pagination_params(page, page_size)

    result = await db.execute(
        query
        .order_by(AgentTrace.started_at.desc())
        .offset(offset)
        .limit(limit)
    )

    items = [
        _serialize_trace(trace)
        for trace in result.scalars().all()
    ]

    return paginated_response(
        items, total or 0, page, page_size
    )


@router.get("/observability/failures")
async def admin_observability_failures(
    hours: int = Query(24, ge=1, le=720),
    user_id: Optional[int] = None,
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)

    query = select(AgentTrace).where(
        AgentTrace.started_at >= since,
        AgentTrace.status.in_(["failed", "error", "failure"]),
    )

    if user_id is not None:
        query = query.where(AgentTrace.user_id == user_id)

    result = await db.execute(
        query
        .order_by(AgentTrace.started_at.desc())
        .limit(limit)
    )

    return {
        "items": [
            {
                "trace_id": str(trace.id),
                "request_id": trace.request_id,
                **_serialize_trace(trace),
            }
            for trace in result.scalars().all()
        ]
    }


@router.get("/observability/models")
async def admin_model_breakdown(
    hours: int = Query(24, ge=1, le=720),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)

    result = await db.execute(
        select(
            LLMEvent.model.label("model_name"),
            func.count(LLMEvent.id).label("calls"),
            func.sum(LLMEvent.input_tokens).label("input_tokens"),
            func.sum(LLMEvent.output_tokens).label("output_tokens"),
            func.sum(LLMEvent.estimated_cost).label("cost"),
        )
        .select_from(LLMEvent)
        .join(AgentTrace, LLMEvent.trace_id == AgentTrace.id)
        .where(
            AgentTrace.started_at >= since,
        )
        .group_by(LLMEvent.model)
        .order_by(func.count(LLMEvent.id).desc())
    )

    return {
        "window_hours": hours,
        "items": [
            {
                "provider": infer_provider(row.model_name),
                "model": row.model_name,
                "calls": row.calls,
                "input_tokens": row.input_tokens or 0,
                "output_tokens": row.output_tokens or 0,
                "estimated_cost_usd": (
                    float(row.cost) if row.cost is not None else None
                ),
            }
            for row in result.all()
        ],
    }


@router.get("/observability/alerts")
async def admin_list_alerts(
    alert_status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    query = select(ObservabilityAlert)

    if alert_status:
        query = query.where(
            ObservabilityAlert.status == alert_status
        )

    result = await db.execute(
        query.order_by(ObservabilityAlert.created_at.desc())
        .limit(100)
    )

    return {
        "items": [
            {
                "id": alert.id,
                "user_id": alert.user_id,
                "record_type": alert.record_type,
                "metric_name": alert.metric_name,
                "threshold": alert.threshold,
                "enabled": alert.enabled,
                "status": alert.status,
                "message": alert.message,
                "created_at": alert.created_at,
                "resolved_at": alert.resolved_at,
            }
            for alert in result.scalars().all()
        ]
    }
