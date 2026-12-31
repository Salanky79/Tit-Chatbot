"""Model invocation and failover for document summaries."""

from __future__ import annotations

import config as cfg

import logging
import os
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from services.llm.client import build_chat_model, normalize_model_name
from prompts.summarization import (
    CUSTOM_LANGUAGE_RULE, ORIGINAL_LANGUAGE_RULE, SUMMARY_SYSTEM_PROMPT,
    VIETNAMESE_LANGUAGE_RULE,
)
from services.localization.language import normalize_summary_language
from services.llm.token_limit_handler import can_fallback_model, is_daily_token_limit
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
            if isinstance(item, str) or (isinstance(item, dict) and item.get("type") == "text")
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
    target_language: str = cfg.SUMMARY_LANGUAGE,
) -> str:
    """Invoke the summarization LLM for a prompt unit.

    SDK xử lý retry hữu hạn trước khi trả lỗi cho service. Lỗi tạm thời có thể
    hạ model; lỗi tài khoản/hết credit không fallback. Nhận text không rỗng từ API,
    không phân loại hoặc sinh thêm theo finish_reason.
    """
    messages = [
        SystemMessage(content=summary_system_prompt(target_language)),
        HumanMessage(content=prompt),
    ]
    operation = f"Summarization ({stage}, group {group_number})"
    candidates = [llm]
    primary_name = getattr(llm, "model_name", None) or getattr(llm, "model", None)
    if isinstance(llm, ChatOpenAI):
        candidates.extend(summary_fallback_models(str(primary_name)))

    last_error: Exception | None = None
    for index, candidate in enumerate(candidates):
        if isinstance(candidate, str):
            candidate = _build_summary_llm(candidate, max_tokens=getattr(llm, "max_tokens", None))
        model_name = getattr(candidate, "model_name", None) or getattr(candidate, "model", "OpenAI")
        try:
            response = candidate.invoke(messages)
        except Exception as exc:
            last_error = exc
            if not can_fallback_model(exc):
                break
            if index + 1 < len(candidates):
                logger.warning(
                    "[ModelFailover] %s failed on %s; trying the next configured model: %s",
                    operation,
                    model_name,
                    exc,
                )
            continue

        metadata = getattr(response, "response_metadata", {})
        metadata = metadata if isinstance(metadata, dict) else {}
        usage = log_token_usage(str(model_name), operation, response)
        details = getattr(response, "usage_metadata", None) or {}
        details = details.get("output_token_details", {}) if isinstance(details, dict) else {}
        output_cap = getattr(candidate, "max_tokens", None)
        if output_cap is None:
            model_kwargs = getattr(candidate, "model_kwargs", {})
            if isinstance(model_kwargs, dict):
                output_cap = model_kwargs.get("max_completion_tokens")
        logger.info(
            "[SummaryCompletion] model=%s stage=%s group=%d estimated_input=%d output_cap=%s "
            "prompt_tokens=%d completion_tokens=%d reasoning_tokens=%s finish_reason=%s",
            model_name, stage, group_number,
            estimate_prompt_tokens(messages[0].content) + estimate_tokens(prompt),
            output_cap if isinstance(output_cap, int) else None,
            usage["prompt_tokens"], usage["completion_tokens"], details.get("reasoning"),
            metadata.get("finish_reason") or "unknown",
        )
        result = _content_text(response)
        if result:
            return result
        last_error = RuntimeError("the model returned an empty result")

    if last_error is None:
        raise RuntimeError(f"Document summarization failed during {operation}.")
    if is_daily_token_limit(last_error):
        logger.error("[RateLimit-TPD] All configured models stopped during %s: %s", operation, last_error)
        raise RuntimeError(
            f"Document summarization stopped by an OpenAI quota or billing limit: {last_error}"
        ) from last_error
    logger.error("[SummarizationError] All configured models failed during %s: %s", operation, last_error)
    raise RuntimeError(f"Document summarization failed during {operation}: {last_error}") from last_error



# =============================================================================
# 02. Khởi tạo model dùng cho map và reduce
# =============================================================================

def summary_fallback_models(model_name: str) -> list[str]:
    """Configured fallbacks may only move down the approved model cost order."""
    ranked = list(cfg.MODEL_OPTIONS)
    configured = os.getenv("SUMMARIZATION_FALLBACK_MODELS", cfg.SUMMARY_FALLBACK_MODELS)
    allowed = set(name.strip() for name in configured.split(","))
    rank = ranked.index(normalize_model_name(model_name))
    return [name for name in reversed(ranked[:rank]) if name in allowed]


def _build_summary_llm(model_name: str | None = None, max_tokens: int | None = None) -> ChatOpenAI:
    """Request the model's published output maximum; preserve explicit RAG caps."""
    model = normalize_model_name(model_name or os.getenv("SUMMARIZATION_MODEL") or cfg.CHAT_MODEL)
    return build_chat_model(
        model,
        temperature=cfg.SUMMARY_TEMPERATURE,
        reasoning_effort=cfg.SUMMARY_REASONING_EFFORT,
        max_tokens=max_tokens if max_tokens is not None else cfg.SUMMARY_MODEL_MAX_COMPLETION_TOKENS[model],
    )


