"""Shared OpenAI Chat Completions client configuration."""

from __future__ import annotations

from typing import Any

from langchain_openai import ChatOpenAI

import config as cfg


def normalize_model_name(model_name: str | None) -> str:
    """Map missing, retired-provider or unapproved model IDs to the server default."""
    name = (model_name or "").strip()
    return name if name in cfg.ALLOWED_MODELS else cfg.DEFAULT_MODEL


def build_chat_model(
    model_name: str | None = None,
    *,
    streaming: bool = False,
    max_tokens: int | None = None,
    temperature: float | None = None,
    timeout: float | None = None,
    reasoning_effort: str = "none",
    **kwargs: Any,
) -> ChatOpenAI:
    """Use the server key, explicit Chat Completions and bounded SDK retries.

    Small structured-output tasks use no reasoning so their existing output
    budgets remain available for visible text. Summary callers opt into low.
    Sampling parameters are omitted when reasoning is enabled.
    """
    if reasoning_effort not in cfg.LLM_REASONING_EFFORTS:
        raise ValueError("Unsupported OpenAI reasoning effort.")
    options: dict[str, Any] = {
        "model": normalize_model_name(model_name),
        "streaming": streaming,
        "stream_usage": True,
        "use_responses_api": False,
        "max_retries": cfg.LLM_MAX_RETRIES,
        "reasoning_effort": reasoning_effort,
    }
    if max_tokens is not None:
        options["max_completion_tokens"] = max_tokens
    if temperature is not None and reasoning_effort == "none":
        options["temperature"] = temperature
    if timeout is not None:
        options["timeout"] = timeout
    return ChatOpenAI(**options, **kwargs)
