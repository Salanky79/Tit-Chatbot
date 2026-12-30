"""OpenAI model invocation for document summaries and RAG evidence."""

from __future__ import annotations

import config as cfg

import logging
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from services.llm.client import create_openai_model
from prompts.summarization import (
    CUSTOM_LANGUAGE_RULE, ORIGINAL_LANGUAGE_RULE, SUMMARY_SYSTEM_PROMPT,
    VIETNAMESE_LANGUAGE_RULE,
)
from services.localization.language import normalize_summary_language
from services.llm.token_limit_handler import is_daily_token_limit, invoke_with_rate_limit_retry
from utils.usage_logging import log_token_usage
from utils.token_utils import estimate_prompt_tokens, estimate_tokens

logger = logging.getLogger(__name__)


# =============================================================================
# 01. Chuẩn hóa nội dung và gọi model
# =============================================================================

def _content_text(response) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "".join(
            item if isinstance(item, str) else item.get("text", "")
            for item in content
            if isinstance(item, str) or (isinstance(item, dict) and item.get("type") in {"text", "output_text"})
        ).strip()
    return ""


def summary_system_prompt(target_language: str) -> str:
    """Use the same source-data policy for single/map/reduce, without agent/tool instructions."""
    target_language = normalize_summary_language(target_language)
    if target_language == "Vietnamese":
        lang_rule = VIETNAMESE_LANGUAGE_RULE
    elif target_language == "auto":
        lang_rule = ORIGINAL_LANGUAGE_RULE
    else:
        lang_rule = CUSTOM_LANGUAGE_RULE.format(language=target_language)
    return SUMMARY_SYSTEM_PROMPT + lang_rule


def _invoke(
    llm: Any,
    prompt: str,
    stage: str,
    group_number: int,
    max_retries: int | None = None,
    target_language: str = cfg.SUMMARY_LANGUAGE,
) -> str:
    """Call Luna with the shared retry policy; never switch models on failure."""
    messages = [
        SystemMessage(content=summary_system_prompt(target_language)),
        HumanMessage(content=prompt),
    ]
    operation = f"Summarization ({stage}, group {group_number})"
    model_name = getattr(llm, "model_name", None) or getattr(llm, "model", cfg.CHAT_MODEL)
    try:
        response = invoke_with_rate_limit_retry(
            lambda: llm.invoke(messages), max_retries=max_retries, operation=operation,
        )
    except Exception as exc:
        if is_daily_token_limit(exc):
            logger.error("[QuotaExhausted] %s: %s", operation, exc)
            raise RuntimeError(f"Document summarization quota exhausted during {operation}: {exc}") from exc
        logger.error("[SummarizationError] %s: %s", operation, exc)
        raise RuntimeError(f"Document summarization failed during {operation}: {exc}") from exc

    metadata = getattr(response, "response_metadata", {})
    metadata = metadata if isinstance(metadata, dict) else {}
    usage = log_token_usage(str(model_name), operation, response)
    details = getattr(response, "usage_metadata", None) or {}
    details = details.get("output_token_details", {}) if isinstance(details, dict) else {}
    logger.info(
        "[SummaryCompletion] model=%s stage=%s group=%d estimated_input=%d output_cap=%s "
        "prompt_tokens=%d completion_tokens=%d reasoning_tokens=%s finish_reason=%s",
        model_name, stage, group_number,
        estimate_prompt_tokens(messages[0].content) + estimate_tokens(prompt),
        getattr(llm, "max_tokens", None),
        usage["prompt_tokens"], usage["completion_tokens"], details.get("reasoning"),
        metadata.get("finish_reason") or metadata.get("status") or "unknown",
    )
    result = _content_text(response)
    if not result:
        raise RuntimeError(f"Document summarization failed during {operation}: the model returned an empty result")
    return result




# =============================================================================
# 02. Khởi tạo model dùng cho map và reduce
# =============================================================================

def _build_summary_model(model_name: str | None = None, max_tokens: int | None = None):
    """Keep model-maximum summary output and explicit RAG output limits."""
    model = model_name if model_name in cfg.ALLOWED_MODELS else cfg.CHAT_MODEL
    cap = max_tokens if max_tokens is not None else cfg.SUMMARY_MODEL_MAX_COMPLETION_TOKENS[model]
    return create_openai_model(model=model, max_tokens=cap)
