from sqlalchemy import select

from telegram_bot.models.agents_trace import AgentTrace
from telegram_bot.models.llm_event import LLMEvent
from telegram_bot.models.tool_event import ToolEvent
from telegram_bot.services.observability.metrics_service import (
    trace_lookup_condition,
)


async def get_trace(db, user_id: int, trace_id: str):
    """Fetch a user's trace plus its LLM and tool events.

    Accepts either the integer primary key or the request_id string.
    """
    trace = await db.scalar(
        select(AgentTrace).where(
            trace_lookup_condition(trace_id),
            AgentTrace.user_id == user_id,
        )
    )

    if trace is None:
        return None

    llm_result = await db.execute(
        select(LLMEvent)
        .where(LLMEvent.trace_id == trace.id)
        .order_by(LLMEvent.created_at.asc())
    )

    tool_result = await db.execute(
        select(ToolEvent)
        .where(ToolEvent.trace_id == trace.id)
        .order_by(ToolEvent.created_at.asc())
    )

    return trace, list(llm_result.scalars().all()), list(tool_result.scalars().all())
