"""LLM provider clients."""
from __future__ import annotations

import os

from ..config import get_settings
from .base import LLMClient, LLMResponse
from .pricing import price_per_mtok

__all__ = ["LLMClient", "LLMResponse", "get_client"]


def get_client(model: str | None = None) -> LLMClient:
    """The configured provider's client, for LLM_MODEL or the given model (used for escalation).

    An unpriced model is refused here, before any call, so spend is never reported as zero (issue 16).
    """
    settings = get_settings()
    model = model or settings.llm_model
    if settings.llm_provider == "fake":
        from .fake import FakeClient

        return FakeClient()
    price_per_mtok(model)
    if settings.llm_provider == "anthropic":
        from .anthropic_client import AnthropicClient

        return AnthropicClient(settings.anthropic_api_key, model, effort=os.getenv("LEDGERLINE_EFFORT", "low") or None)
    if settings.llm_provider == "openai_compat":
        from .openai_compat import OpenAICompatClient

        return OpenAICompatClient(settings.openai_base_url, settings.openai_api_key, model)
    raise ValueError(f"Unknown LLM_PROVIDER {settings.llm_provider!r}")
