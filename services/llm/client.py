"""OpenAI Responses client shared by chat, documents, vision and memory."""

from typing import Any

from langchain_openai import ChatOpenAI

import config as cfg


def create_openai_model(
    model: str | None = None,
    *,
    streaming: bool = False,
    max_tokens: int | None = None,
    timeout: float | None = None,
    callbacks: list[Any] | None = None,
) -> ChatOpenAI:
    """Keep model reasoning defaults and application-owned conversation state.

    ``max_tokens`` is translated by LangChain to Responses' max_output_tokens.
    SDK retries are disabled because the application already controls retrying.
    Encrypted reasoning can accompany tool turns without storing responses on
    OpenAI or exposing that opaque content to the frontend.
    """
    selected = model.strip() if isinstance(model, str) else ""
    options: dict[str, Any] = {
        "model": selected if selected in cfg.ALLOWED_MODELS else cfg.DEFAULT_MODEL,
        "use_responses_api": True,
        "output_version": "responses/v1",
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "streaming": streaming,
        "stream_usage": True,
        "max_retries": 0,
    }
    if streaming:
        options["reasoning"] = {"summary": "auto"}
    if max_tokens is not None:
        options["max_tokens"] = max_tokens
    if timeout is not None:
        options["timeout"] = timeout
    if callbacks is not None:
        options["callbacks"] = callbacks
    return ChatOpenAI(**options)
