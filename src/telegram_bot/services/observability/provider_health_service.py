from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select

from telegram_bot.models.agents_trace import AgentTrace
from telegram_bot.models.llm_event import LLMEvent
from telegram_bot.services.observability.metrics_service import infer_provider


async def get_provider_health(db, user_id: int):
    since = datetime.now(timezone.utc) - timedelta(minutes=15)

    rows = await db.execute(
        select(
            LLMEvent.model,
            func.count(LLMEvent.id),
            func.sum(case((LLMEvent.status == "failed", 1), else_=0)),
        )
        .select_from(LLMEvent)
        .join(AgentTrace, LLMEvent.trace_id == AgentTrace.id)
        .where(
            AgentTrace.user_id == user_id,
            LLMEvent.created_at >= since,
        )
        .group_by(LLMEvent.model)
    )

    output: dict[str, dict] = {}
    for model_name, total, failures in rows.all():
        name = infer_provider(model_name)
        entry = output.setdefault(
            name,
            {
                "external_status": "unknown",
                "observed_calls": 0,
                "observed_failures": 0,
            },
        )
        entry["observed_calls"] += total or 0
        entry["observed_failures"] += int(failures or 0)

    return output
