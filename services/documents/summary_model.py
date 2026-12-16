"""Model invocation and failover for document summaries."""

from __future__ import annotations

import config as cfg
from config import MAP_SUMMARY_OUTPUT_TOKENS, FINAL_SUMMARY_OUTPUT_TOKENS

import logging
import os
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from prompts.summarization import (
    CUSTOM_LANGUAGE_RULE, ORIGINAL_LANGUAGE_RULE, SUMMARY_SYSTEM_PROMPT,
    VIETNAMESE_LANGUAGE_RULE,
)
from services.localization.language import normalize_summary_language
from services.llm.token_limit_handler import is_daily_token_limit, invoke_with_rate_limit_retry
from utils.usage_logging import log_token_usage
from utils.token_utils import estimate_prompt_tokens, estimate_tokens

logger = logging.getLogger(__name__)


class SummaryOutputLimitError(RuntimeError):
    """A response stopped at its output cap and must never become a checkpoint."""
    def __init__(self, stage: str, finish_reason: str):
        super().__init__(f"Summary output limit reached during {stage} ({finish_reason}).")
        self.completed_groups: list[tuple[int, str]] = []
        self.total_groups = 1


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
    max_retries: int | None = None,
    target_language: str = cfg.SUMMARY_LANGUAGE,
) -> str:
    """Invoke the summarization LLM for a prompt unit.

    Retry rate limit theo chính sách hiện có; nếu model lỗi hoặc hết quota ngày,
    lần lượt thử các model dự phòng đã cấu hình.
    """
    messages = [
        SystemMessage(content=summary_system_prompt(target_language)),
        HumanMessage(content=prompt),
    ]
    operation = f"Summarization ({stage}, group {group_number})"
    candidates = [llm]
    primary_name = getattr(llm, "model_name", None) or getattr(llm, "model", None)
    if isinstance(llm, ChatGroq):
        configured = os.getenv(
            "SUMMARIZATION_FALLBACK_MODELS",
            cfg.SUMMARY_FALLBACK_MODELS,
        )
        fallback_names = [name.strip() for name in configured.split(",") if name.strip()]
        fallback_names = [name for name in dict.fromkeys(fallback_names) if name != primary_name]
        candidates.extend(
            _build_groq_llm(name, max_tokens=getattr(llm, "max_tokens", MAP_SUMMARY_OUTPUT_TOKENS))
            for name in fallback_names
        )

    last_error: Exception | None = None
    for index, candidate in enumerate(candidates):
        model_name = getattr(candidate, "model_name", None) or getattr(candidate, "model", "Groq-LLM")
        try:
            response = invoke_with_rate_limit_retry(
                lambda candidate=candidate: candidate.invoke(messages),
                max_retries=max_retries,
                operation=operation,
            )
        except Exception as exc:
            last_error = exc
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
        finish_reason = str(metadata.get("finish_reason") or "unknown").lower()
        usage = log_token_usage(str(model_name), operation, response)
        details = (getattr(response, "usage_metadata", None) or {})
        details = details.get("output_token_details", {}) if isinstance(details, dict) else {}
        reasoning_tokens = details.get("reasoning") if isinstance(details, dict) else None
        output_cap = getattr(candidate, "max_tokens", None)
        logger.info(
            "[SummaryCompletion] model=%s stage=%s group=%d estimated_input=%d output_cap=%s "
            "prompt_tokens=%d completion_tokens=%d reasoning_tokens=%s finish_reason=%s",
            model_name, stage, group_number,
            estimate_prompt_tokens(messages[0].content) + estimate_tokens(prompt),
            output_cap if isinstance(output_cap, int) else None,
            usage["prompt_tokens"], usage["completion_tokens"], reasoning_tokens, finish_reason,
        )
        if finish_reason in {"length", "max_tokens", "max_output_tokens"}:
            raise SummaryOutputLimitError(stage, finish_reason)
        result = _content_text(response)
        if result:
            return result
        last_error = RuntimeError("the model returned an empty result")

    if last_error is None:
        raise RuntimeError(f"Document summarization failed during {operation}.")
    if is_daily_token_limit(last_error):
        logger.error("[RateLimit-TPD] All configured models stopped during %s: %s", operation, last_error)
        raise RuntimeError(
            f"Document summarization rate limit exceeded (Đã hết hạn mức token trong ngày): {last_error}"
        ) from last_error
    logger.error("[SummarizationError] All configured models failed during %s: %s", operation, last_error)
    raise RuntimeError(f"Document summarization failed during {operation}: {last_error}") from last_error



# =============================================================================
# 02. Khởi tạo model dùng cho map và reduce
# =============================================================================

def _build_groq_llm(model_name: str | None = None, max_tokens: int = FINAL_SUMMARY_OUTPUT_TOKENS) -> ChatGroq:
    model = model_name or os.getenv("SUMMARIZATION_MODEL") or cfg.CHAT_MODEL
    kwargs = {"reasoning_effort": cfg.SUMMARY_REASONING_EFFORT} if model.startswith("openai/gpt-oss") else {}
    return ChatGroq(
        model=model,
        temperature=cfg.SUMMARY_TEMPERATURE,
        max_tokens=max_tokens,
        **kwargs,
    )


