"""LLM providers: Claude (Anthropic API) and any OpenAI-compatible local server."""

from __future__ import annotations

from churchclips.core.settings import ModelPrice, Settings
from churchclips.llm.base import (
    Completion,
    LLMError,
    LLMRequest,
    Provider,
    Usage,
    strict_schema,
)


def get_provider(
    settings: Settings, provider: str | None = None, model: str | None = None
) -> Provider:
    which = provider or settings.llm.provider
    if which == "anthropic":
        from churchclips.llm.anthropic import Claude

        return Claude(settings.llm.anthropic, model)
    if which == "openai_compatible":
        from churchclips.llm.openai_compatible import Local

        return Local(settings.llm.openai_compatible, model)
    if which == "builtin":
        from churchclips.llm.builtin import Builtin

        return Builtin(settings, model)
    raise LLMError(f"Unknown LLM provider {which!r}: use anthropic, openai_compatible or builtin.")


def estimate_cost(prices: dict[str, ModelPrice], model: str, usage: Usage) -> float | None:
    """US dollars, from the prices in config. None when the model has no price there."""
    price = prices.get(model)
    if price is None:
        return None
    read = (
        price.cache_read_per_mtok if price.cache_read_per_mtok is not None else price.input_per_mtok
    )
    write = (
        price.cache_write_per_mtok
        if price.cache_write_per_mtok is not None
        else price.input_per_mtok
    )
    dollars = (
        usage.input_tokens * price.input_per_mtok
        + usage.cache_read_tokens * read
        + usage.cache_write_tokens * write
        + usage.output_tokens * price.output_per_mtok
    ) / 1_000_000
    return round(dollars, 6)


__all__ = [
    "Completion",
    "LLMError",
    "LLMRequest",
    "Provider",
    "Usage",
    "estimate_cost",
    "get_provider",
    "strict_schema",
]
