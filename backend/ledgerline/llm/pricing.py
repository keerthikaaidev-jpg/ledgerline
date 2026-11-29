"""Token pricing for the cost dashboard, the llm_calls table and the batch spending cap.

USD per **million** tokens (input, output), from Anthropic's and OpenAI's pricing pages (checked Nov 2026).
The starter's table had these values divided by 1000 (e.g. Opus 5.5 at 0.004/0.020), which is why the dashboard
showed about Rs 15 for a month the provider billed about $165.
"""
from __future__ import annotations

import os

USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-opus-4-5": (5.00, 25.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
    "gpt-4o-mini": (0.15, 0.60),
    "fake": (0.0, 0.0),  # the offline test client
}


class UnknownModelPrice(ValueError):
    """A model with no known price. Refused rather than costed at zero, so spend is never under-reported."""


def price_per_mtok(model: str) -> tuple[float, float]:
    """(input, output) USD per million tokens. LEDGERLINE_PRICE_PER_MTOK="in,out" prices an unlisted model,
    for example a local Ollama model ("0,0")."""
    if model in USD_PER_MTOK:
        return USD_PER_MTOK[model]
    override = os.getenv("LEDGERLINE_PRICE_PER_MTOK", "").strip()
    if override:
        inp, out = (float(x) for x in override.split(","))
        return inp, out
    raise UnknownModelPrice(
        f"no price for model {model!r}: add it to ledgerline/llm/pricing.py or set LEDGERLINE_PRICE_PER_MTOK=in,out"
    )


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    input_price, output_price = price_per_mtok(model)
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000
