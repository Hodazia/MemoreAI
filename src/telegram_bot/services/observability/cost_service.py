"""Estimated LLM cost helpers (USD per 1M tokens)."""

from decimal import Decimal, ROUND_HALF_UP

from telegram_bot.core.config import get_settings

settings = get_settings()

# USD per 1 million tokens. gpt-4o-mini rates come from settings so operators
# can override them via LLM_MODEL_INPUT_COST / LLM_MODEL_OUTPUT_COST.
MODEL_PRICING: dict[str, dict[str, Decimal]] = {
    "gpt-4o-mini": {
        "input": Decimal(settings.llm_model_input_cost),
        "output": Decimal(settings.llm_model_output_cost),
    },
    "gpt-4o": {
        "input": Decimal("2.50"),
        "output": Decimal("10.00"),
    },
    "gpt-4.1-mini": {
        "input": Decimal("0.40"),
        "output": Decimal("1.60"),
    },
    "gpt-4.1": {
        "input": Decimal("2.00"),
        "output": Decimal("8.00"),
    },
}


def _find_rates(model_name: str) -> dict[str, Decimal] | None:
    # Longest prefix match handles dated snapshots like gpt-4o-mini-2024-07-18.
    for key in sorted(MODEL_PRICING, key=len, reverse=True):
        if model_name == key or model_name.startswith(f"{key}-"):
            return MODEL_PRICING[key]
    return None


def estimate_cost_usd(
    model_name: str | None,
    input_tokens: int | None,
    output_tokens: int | None,
) -> float | None:
    if not model_name:
        return None
    if input_tokens is None and output_tokens is None:
        return None

    rates = _find_rates(model_name)
    if rates is None:
        return None

    input_cost = Decimal(input_tokens or 0) * rates["input"] / Decimal("1000000")
    output_cost = Decimal(output_tokens or 0) * rates["output"] / Decimal("1000000")

    total = (input_cost + output_cost).quantize(
        Decimal("0.00000001"),
        rounding=ROUND_HALF_UP,
    )
    return float(total)
