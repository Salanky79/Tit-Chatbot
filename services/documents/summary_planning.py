"""Deterministic input layout shared across summary attempts."""

from __future__ import annotations

import config as cfg
from config import DEFAULT_INPUT_TOKEN_BUDGET, REDUCE_INPUT_TOKEN_BUDGET

import math
import os
import hashlib
import json
from dataclasses import dataclass
from typing import Sequence

from langchain_core.documents import Document

from services.documents.summary_model import summary_system_prompt
from utils.token_utils import CHARS_PER_TOKEN, estimate_prompt_tokens, estimate_tokens

@dataclass(frozen=True)
class SummarySettings:
    """Validate token budgets and config.py scheduling settings per request."""

    input_tokens: int = DEFAULT_INPUT_TOKEN_BUDGET
    reduce_tokens: int = REDUCE_INPUT_TOKEN_BUDGET
    workers: int = cfg.SUMMARY_WORKERS
    stagger_seconds: float = cfg.SUMMARY_STAGGER_SECONDS
    map_output_tokens: int = cfg.MAP_SUMMARY_OUTPUT_TOKENS
    reduce_output_tokens: int = cfg.REDUCE_SUMMARY_OUTPUT_TOKENS
    final_output_tokens: int = cfg.FINAL_SUMMARY_OUTPUT_TOKENS
    framing_tokens: int = cfg.SUMMARY_FRAMING_TOKENS

    def __post_init__(self) -> None:
        if self.input_tokens < cfg.MIN_SUMMARY_BUDGET or self.reduce_tokens < cfg.MIN_SUMMARY_BUDGET:
            raise ValueError(f"Summary input and reduce budgets must be at least {cfg.MIN_SUMMARY_BUDGET} tokens.")
        if self.workers < 1:
            raise ValueError("SUMMARY_WORKERS must be positive.")
        if not math.isfinite(self.stagger_seconds) or self.stagger_seconds < 0:
            raise ValueError("Summary stagger must be finite and non-negative.")
        if min(self.map_output_tokens, self.reduce_output_tokens, self.final_output_tokens) < 1 or self.framing_tokens < 0:
            raise ValueError("Summary output limits must be positive and the safety margin non-negative.")

    def output_tokens(self, stage: str) -> int:
        if stage == "map":
            return self.map_output_tokens
        if stage.startswith("reduce:"):
            return self.reduce_output_tokens
        return self.final_output_tokens

    def checkpoint_stage(self, stage: str, prompts: list[str], language: str) -> str:
        """Namespace the existing stage field by the exact work being cached."""
        signature = {
            "prompts": prompts, "system": summary_system_prompt(language),
            "input_tokens": self.input_tokens, "reduce_tokens": self.reduce_tokens,
            "output_tokens": self.output_tokens(stage), "framing_tokens": self.framing_tokens,
            "reasoning_effort": cfg.SUMMARY_REASONING_EFFORT,
        }
        digest = hashlib.sha256(json.dumps(signature, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
        return f"{stage}@{digest}"

    @classmethod
    def from_env(cls, input_tokens: int | None = None) -> SummarySettings:
        return cls(
            input_tokens=int(os.getenv("SUMMARIZATION_MAX_INPUT_TOKENS", str(DEFAULT_INPUT_TOKEN_BUDGET)))
            if input_tokens is None else input_tokens,
            reduce_tokens=int(os.getenv("SUMMARIZATION_REDUCE_INPUT_TOKENS", str(REDUCE_INPUT_TOKEN_BUDGET))),
            workers=cfg.SUMMARY_WORKERS,
            stagger_seconds=cfg.SUMMARY_STAGGER_SECONDS,
        )


def text_budget(limit: int, template: str, language: str, output_tokens: int,
                framing_tokens: int = cfg.SUMMARY_FRAMING_TOKENS) -> int:
    instruction = template.format(language=language_phrase(language), documents="")
    overhead = estimate_prompt_tokens(summary_system_prompt(language) + instruction)
    return limit - output_tokens - overhead - framing_tokens


def language_phrase(language: str) -> str:
    return "" if language == "auto" else f" in {language}"


def _verified_overlap(previous: Document | None, current: Document) -> int:
    if previous is None or current.metadata.get("page") is None:
        return 0
    if previous.metadata.get("page") != current.metadata["page"]:
        return 0
    start, prior = current.metadata.get("start_index"), previous.metadata.get("start_index")
    if not isinstance(start, int) or not isinstance(prior, int) or not 0 <= prior <= start:
        return 0
    offset = start - prior
    old, new = previous.page_content, current.page_content
    count = min(len(old) - offset, len(new))
    if count > 0 and old[offset:offset + count] == new[:count]:
        return count
    return 0


def page_texts(documents: Sequence[Document]) -> list[str]:
    """Rebuild runs of adjacent chunks when their offsets and shared text agree."""
    parts: list[str] = []
    fragments: list[str] = []
    previous = None

    for doc in documents:
        text = doc.page_content
        if not text or not text.strip():
            continue
        overlap = _verified_overlap(previous, doc)
        if overlap == len(text):
            continue
        if overlap:
            fragments.append(text[overlap:])
        else:
            if fragments:
                parts.append("".join(fragments))
            page = doc.metadata.get("page")
            fragments = [f"[Page {page}]\n" if page is not None else "", text]
        previous = doc

    if not fragments:
        raise ValueError("The selected document has no readable content to summarize.")
    parts.append("".join(fragments))
    return parts


def groups_by_budget(items: Sequence[str], budget: int) -> list[list[str]]:
    """Pack text without losing characters or exceeding the estimated text budget."""
    if budget < 1:
        raise ValueError("Text budget must be positive.")
    part_size = max(1, int(budget * CHARS_PER_TOKEN))
    groups: list[list[str]] = []
    current: list[str] = []
    for item in items:
        for offset in range(0, len(item), part_size):
            part = item[offset:offset + part_size]
            if current and estimate_tokens("\n\n".join([*current, part])) > budget:
                groups.append(current)
                current = []
            current.append(part)
    if current:
        groups.append(current)
    return groups
