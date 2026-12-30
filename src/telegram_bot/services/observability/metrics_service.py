from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, or_, select

from telegram_bot.models.agents_trace import AgentTrace
from telegram_bot.models.llm_event import LLMEvent


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def infer_provider(model_name: str | None) -> str:
    m = (model_name or "").lower()
    if m.startswith(("gpt-", "o1", "o3", "o4", "chatgpt", "text-embedding", "openai")):
        return "openai"
    if m.startswith("claude"):
        return "anthropic"
    if "gemini" in m or m.startswith("google"):
        return "google"
    return "unknown"


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def trace_latency_ms(trace: AgentTrace) -> int | None:
    """Compute trace duration from started_at -> completed_at (ms)."""
    started = _as_utc(getattr(trace, "started_at", None))
    completed = _as_utc(getattr(trace, "completed_at", None))
    if started is None or completed is None:
        return None
    return max(0, int((completed - started).total_seconds() * 1000))


def trace_latency_expr():
    """SQL expression for trace latency in milliseconds (NULL if unfinished)."""
    return func.extract(
        "epoch",
        AgentTrace.completed_at - AgentTrace.started_at,
    ) * 1000.0


def trace_lookup_condition(trace_id: str | int):
    """Match an AgentTrace by numeric primary key or request_id string."""
    value = str(trace_id).strip()
    if value.isdigit():
        return or_(AgentTrace.id == int(value), AgentTrace.request_id == value)
    return AgentTrace.request_id == value


async def get_summary(db, user_id: int, hours: int = 24):
    start = utc_now() - timedelta(hours=hours)

    result = await db.execute(
        select(
            func.count(AgentTrace.id).label("total"),
            func.sum(
                case((AgentTrace.status == "success", 1), else_=0)
            ).label("successes"),
            func.sum(
                case((AgentTrace.status.in_(["failed", "error", "failure"]), 1), else_=0)
            ).label("failures"),
            func.avg(trace_latency_expr()).label("avg_latency"),
        ).where(
            AgentTrace.user_id == user_id,
            AgentTrace.started_at >= start,
        )
    )

    row = result.one()
    total = row.total or 0
    successes = row.successes or 0
    failures = row.failures or 0

    return {
        "period_hours": hours,
        "total": total,
        "successes": successes,
        "failures": failures,
        "success_rate": (successes / total * 100) if total else None,
        "avg_latency_ms": (
            float(row.avg_latency) if row.avg_latency is not None else None
        ),
    }


async def get_cost_summary(db, user_id: int, hours: int = 24):
    start = utc_now() - timedelta(hours=hours)

    result = await db.execute(
        select(
            func.sum(LLMEvent.input_tokens),
            func.sum(LLMEvent.output_tokens),
            func.sum(LLMEvent.estimated_cost),
        )
        .select_from(LLMEvent)
        .join(AgentTrace, LLMEvent.trace_id == AgentTrace.id)
        .where(
            AgentTrace.user_id == user_id,
            LLMEvent.created_at >= start,
        )
    )

    input_tokens, output_tokens, cost = result.one()
    in_toks = int(input_tokens or 0)
    out_toks = int(output_tokens or 0)

    return {
        "period_hours": hours,
        "input_tokens": in_toks,
        "output_tokens": out_toks,
        "total_tokens": in_toks + out_toks,
        "estimated_cost_usd": float(cost) if cost is not None else 0.0,
    }


async def get_model_breakdown(
    db,
    user_id: int,
    hours: int = 24,
):
    start = utc_now() - timedelta(hours=hours)

    result = await db.execute(
        select(
            LLMEvent.model.label("model_name"),
            func.count(LLMEvent.id).label("calls"),
            func.sum(
                case((LLMEvent.status == "failed", 1), else_=0)
            ).label("failures"),
            func.avg(LLMEvent.latency_ms).label("avg_latency"),
            func.sum(LLMEvent.estimated_cost).label("cost"),
        )
        .select_from(LLMEvent)
        .join(AgentTrace, LLMEvent.trace_id == AgentTrace.id)
        .where(
            AgentTrace.user_id == user_id,
            LLMEvent.created_at >= start,
        )
        .group_by(LLMEvent.model)
        .order_by(func.count(LLMEvent.id).desc())
    )

    return [
        {
            "provider": infer_provider(row.model_name),
            "model": row.model_name or "unknown",
            "calls": row.calls,
            "failures": row.failures or 0,
            "avg_latency_ms": (
                float(row.avg_latency) if row.avg_latency is not None else None
            ),
            "estimated_cost_usd": float(row.cost or 0.0),
        }
        for row in result
    ]


async def get_recent_failures(
    db,
    user_id: int,
    limit: int = 10,
):
    result = await db.execute(
        select(LLMEvent)
        .join(AgentTrace, LLMEvent.trace_id == AgentTrace.id)
        .where(
            AgentTrace.user_id == user_id,
            LLMEvent.status == "failed",
        )
        .order_by(LLMEvent.created_at.desc())
        .limit(min(max(limit, 1), 50))
    )

    return list(result.scalars().all())


async def get_latency_summary(
    db,
    user_id: int,
    hours: int = 24,
):
    start = utc_now() - timedelta(hours=hours)

    latency = trace_latency_expr()
    result = await db.execute(
        select(latency)
        .where(
            AgentTrace.user_id == user_id,
            AgentTrace.started_at >= start,
            AgentTrace.completed_at.is_not(None),
        )
        .order_by(latency.asc())
    )

    values = [float(row[0]) for row in result.all() if row[0] is not None]

    if not values:
        return {
            "count": 0,
            "average_ms": None,
            "p95_ms": None,
            "slowest_ms": None,
        }

    # Nearest-rank percentile over recorded trace latencies.
    p95_index = max(0, int(0.95 * len(values) + 0.999999) - 1)

    return {
        "count": len(values),
        "average_ms": sum(values) / len(values),
        "p95_ms": values[p95_index],
        "slowest_ms": max(values),
    }
