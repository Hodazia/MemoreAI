import logging
import time
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.outputs import LLMResult

from telegram_bot.core.database import AsyncSessionLocal
from telegram_bot.models.agents_trace import AgentTrace
from telegram_bot.models.llm_event import LLMEvent
from telegram_bot.models.tool_event import ToolEvent
from telegram_bot.services.observability.cost_service import estimate_cost_usd

logger = logging.getLogger(__name__)

_MAX_IO_CHARS = 2000


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def safe_error(exc: BaseException) -> tuple[str, str]:
    err_type = type(exc).__name__[:100]
    detail = str(exc).strip().replace("\n", " ")[:500]
    message = f"{err_type}: {detail}" if detail else err_type
    return err_type, message


def _tokens_from_mapping(data: Any) -> tuple[int | None, int | None]:
    if not isinstance(data, dict):
        return None, None
    input_tokens = data.get("input_tokens", data.get("prompt_tokens"))
    output_tokens = data.get("output_tokens", data.get("completion_tokens"))
    if input_tokens is None and output_tokens is None:
        return None, None
    return (
        int(input_tokens) if input_tokens is not None else 0,
        int(output_tokens) if output_tokens is not None else 0,
    )


def extract_usage(response: Any) -> tuple[int | None, int | None]:
    """Extract (input_tokens, output_tokens) from LangChain LLMResult/messages.

    Handles OpenAI's LLMResult.llm_output['token_usage'] and
    ChatGeneration.message.usage_metadata without double counting.
    """
    # 1. LLMResult.llm_output (OpenAI token_usage summary).
    llm_output = getattr(response, "llm_output", None)
    if isinstance(llm_output, dict):
        for key in ("token_usage", "usage"):
            inp, out = _tokens_from_mapping(llm_output.get(key))
            if inp is not None or out is not None:
                return inp, out

    # 2. Generations -> message.usage_metadata / response_metadata.
    generations = getattr(response, "generations", None)
    if isinstance(generations, list) and generations:
        total_in, total_out = 0, 0
        found = False
        for batch in generations:
            gens = batch if isinstance(batch, (list, tuple)) else [batch]
            for gen in gens:
                message = getattr(gen, "message", gen)
                usage_meta = getattr(message, "usage_metadata", None)
                inp, out = _tokens_from_mapping(usage_meta)
                if inp is None and out is None:
                    resp_meta = getattr(message, "response_metadata", None)
                    if isinstance(resp_meta, dict):
                        inp, out = _tokens_from_mapping(
                            resp_meta.get("token_usage") or resp_meta.get("usage")
                        )
                if inp is not None or out is not None:
                    found = True
                    total_in += inp or 0
                    total_out += out or 0
        if found:
            return total_in, total_out

    # 3. Direct message-like object.
    inp, out = _tokens_from_mapping(getattr(response, "usage_metadata", None))
    if inp is not None or out is not None:
        return inp, out

    resp_meta = getattr(response, "response_metadata", None)
    if isinstance(resp_meta, dict):
        for key in ("token_usage", "usage"):
            inp, out = _tokens_from_mapping(resp_meta.get(key))
            if inp is not None or out is not None:
                return inp, out

    return None, None


class ObservabilityCollector(AsyncCallbackHandler):
    """Collects LLM and tool events for one agent execution.

    Events are held in memory during the run and persisted together into the
    AgentTrace / LLMEvent / ToolEvent tables after execution.
    """

    def __init__(
        self,
        user_id: int,
        *,
        conversation_id: int | None = None,
    ) -> None:
        self.user_id = user_id
        self.conversation_id = conversation_id
        # Public correlation ID stored in AgentTrace.request_id.
        self.trace_id = str(uuid4())
        self.db_trace_id: int | None = None
        self.started_at = utc_now()
        self._started_clock = time.perf_counter()
        self.events: list[dict[str, Any]] = []
        self._run_started: dict[str, float] = {}
        self._run_event_index: dict[str, int] = {}
        self.status = "running"
        self.error_message: str | None = None
        self.input_message: str | None = None
        self.output_message: str | None = None
        self._persisted = False

    def _start_event(
        self,
        run_id: Any,
        event_type: str,
        name: str,
        model_name: str | None = None,
    ) -> None:
        run_key = str(run_id)
        self._run_started[run_key] = time.perf_counter()

        event = {
            "event_type": event_type,
            "name": (name or "unknown")[:150],
            "model_name": model_name[:150] if model_name else None,
            "status": "running",
            "started_at": utc_now(),
            "latency_ms": None,
            "input_tokens": None,
            "output_tokens": None,
            "estimated_cost": None,
            "error_message": None,
        }
        self._run_event_index[run_key] = len(self.events)
        self.events.append(event)

    def _finish_event(
        self,
        run_id: Any,
        status: str,
        error: BaseException | None = None,
    ) -> None:
        run_key = str(run_id)
        index = self._run_event_index.get(run_key)
        if index is None:
            return

        event = self.events[index]
        started = self._run_started.get(run_key)

        event["status"] = status
        if started is not None:
            event["latency_ms"] = max(
                0, int((time.perf_counter() - started) * 1000)
            )

        if error is not None:
            _, event["error_message"] = safe_error(error)

    async def on_llm_start(
        self,
        serialized: dict[str, Any],
        prompts: list[str],
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        kwargs_metadata = kwargs.get("metadata") or {}
        invocation_params = kwargs.get("invocation_params") or {}
        model_name = (
            invocation_params.get("model")
            or invocation_params.get("model_name")
            or kwargs_metadata.get("ls_model_name")
            or kwargs_metadata.get("model_name")
            or (serialized or {}).get("name")
            or "unknown"
        )
        self._start_event(run_id, "llm", str(model_name), str(model_name))

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        kwargs_metadata = kwargs.get("metadata") or {}
        invocation_params = kwargs.get("invocation_params") or {}
        model_name = (
            invocation_params.get("model")
            or invocation_params.get("model_name")
            or kwargs_metadata.get("ls_model_name")
            or "unknown"
        )
        self._start_event(run_id, "llm", str(model_name), str(model_name))

    async def on_llm_end(
        self,
        response: LLMResult,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        input_tokens, output_tokens = extract_usage(response)
        self._finish_event(run_id, "success")

        index = self._run_event_index.get(str(run_id))
        if index is not None:
            event = self.events[index]
            model_name = event["model_name"] or "unknown"
            event["input_tokens"] = input_tokens
            event["output_tokens"] = output_tokens
            event["estimated_cost"] = estimate_cost_usd(
                model_name,
                input_tokens,
                output_tokens,
            )

    async def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        self._finish_event(run_id, "failed", error)

    async def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        self._start_event(
            run_id,
            "tool",
            str((serialized or {}).get("name", "tool")),
        )

    async def on_tool_end(
        self,
        output: Any,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        # Tools that handle their own errors (e.g. MCPAdapter via
        # handle_tool_error, or ToolNode catching ToolException) emit an error
        # ToolMessage instead of raising, so detect it here.
        if getattr(output, "status", None) == "error":
            content = getattr(output, "content", None)
            text = content if isinstance(content, str) else str(content)
            self._finish_event(run_id, "failed", RuntimeError(text))
            return
        self._finish_event(run_id, "success")

    async def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        self._finish_event(run_id, "failed", error)

    def mark_failed(self, exc: BaseException) -> None:
        self.status = "failed"
        _, self.error_message = safe_error(exc)

    def mark_success(self) -> None:
        self.status = "success"

    async def persist(self) -> None:
        if self._persisted:
            return

        completed_at = utc_now()

        try:
            async with AsyncSessionLocal() as db:
                trace = AgentTrace(
                    request_id=self.trace_id,
                    user_id=self.user_id,
                    conversation_id=self.conversation_id,
                    status=self.status,
                    input_message=(
                        self.input_message[:_MAX_IO_CHARS]
                        if self.input_message
                        else None
                    ),
                    output_message=(
                        self.output_message[:_MAX_IO_CHARS]
                        if self.output_message
                        else None
                    ),
                    error_message=self.error_message,
                    started_at=self.started_at,
                    completed_at=completed_at,
                    created_at=self.started_at,
                )
                db.add(trace)
                await db.flush()  # assigns integer trace.id

                for item in self.events:
                    status = "failed" if item["status"] == "failed" else "success"
                    created_at = item["started_at"] or completed_at

                    if item["event_type"] == "tool":
                        db.add(
                            ToolEvent(
                                trace_id=trace.id,
                                tool_name=(item["name"] or "tool")[:150],
                                status=status,
                                latency_ms=item["latency_ms"],
                                error_message=item["error_message"],
                                created_at=created_at,
                            )
                        )
                    else:
                        cost = item["estimated_cost"]
                        db.add(
                            LLMEvent(
                                trace_id=trace.id,
                                model=(
                                    item["model_name"] or item["name"] or "unknown"
                                )[:150],
                                input_tokens=item["input_tokens"] or 0,
                                output_tokens=item["output_tokens"] or 0,
                                estimated_cost=float(cost) if cost is not None else 0.0,
                                latency_ms=item["latency_ms"],
                                status=status,
                                created_at=created_at,
                            )
                        )

                await db.commit()
                self.db_trace_id = trace.id
                self._persisted = True

        except Exception:
            # Observability must never break the agent's response path.
            logger.exception(
                "Could not persist observability trace %s",
                self.trace_id,
            )
