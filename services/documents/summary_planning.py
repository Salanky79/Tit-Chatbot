"""Deterministic input layout shared across summary attempts."""

from __future__ import annotations

import config as cfg
from config import DEFAULT_INPUT_TOKEN_BUDGET, REDUCE_INPUT_TOKEN_BUDGET

import math
import os
import hashlib
import json
import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass
from typing import Sequence

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from services.documents.summary_model import summary_system_prompt
from utils.token_utils import CHARS_PER_TOKEN, estimate_prompt_tokens, estimate_tokens

@dataclass(frozen=True)
class SummarySettings:
    """Validate token budgets and config.py scheduling settings per request."""

    input_tokens: int = DEFAULT_INPUT_TOKEN_BUDGET
    reduce_tokens: int = REDUCE_INPUT_TOKEN_BUDGET
    workers: int = cfg.SUMMARY_WORKERS
    stagger_seconds: float = cfg.SUMMARY_STAGGER_SECONDS
    framing_tokens: int = cfg.SUMMARY_FRAMING_TOKENS

    def __post_init__(self) -> None:
        if self.input_tokens < cfg.MIN_SUMMARY_BUDGET or self.reduce_tokens < cfg.MIN_SUMMARY_BUDGET:
            raise ValueError(f"Summary input and reduce budgets must be at least {cfg.MIN_SUMMARY_BUDGET} tokens.")
        if self.workers < 1:
            raise ValueError("SUMMARY_WORKERS must be positive.")
        if not math.isfinite(self.stagger_seconds) or self.stagger_seconds < 0:
            raise ValueError("Summary stagger must be finite and non-negative.")
        if self.framing_tokens < 0:
            raise ValueError("The summary safety margin must be non-negative.")

    def checkpoint_stage(self, stage: str, prompts: list[str], language: str, *, model_name: str | None = None) -> str:
        """Namespace the existing stage field by the exact work being cached."""
        signature = {
            "output_policy": "openai-model-maximum-v1",
            "provider": cfg.LLM_PROVIDER,
            "model": model_name,
            "model_output_tokens": cfg.SUMMARY_MODEL_MAX_COMPLETION_TOKENS,
            "stage": stage,
            "prompts": prompts, "system": summary_system_prompt(language),
            "input_tokens": self.input_tokens, "reduce_tokens": self.reduce_tokens,
            "framing_tokens": self.framing_tokens,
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


def text_budget(limit: int, template: str, language: str, output_tokens: int = 0,
                framing_tokens: int = cfg.SUMMARY_FRAMING_TOKENS) -> int:
    """Reserve prompt/margin from input; only RAG evidence also reserves output."""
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


def _is_source_heading(line: str) -> bool:
    """Match structure without changing OCR text or treating legal clauses as headings."""
    normalized = "".join(char for char in unicodedata.normalize("NFD", line.casefold())
                         if not unicodedata.combining(char)).replace("đ", "d")
    return bool(re.match(
        r"^(?:(?:dieu|article)\s*\d+(?=\s|[.:)]|$)|"
        r"(?:chuong|muc|phan|chapter|section|part)\s*(?:\d+|[ivxlcdm]+)(?=\s|[.:)_]|$)|"
        r"#{1,6}\s+\S)", normalized.strip(),
    ))


def source_groups_by_budget(items: Sequence[str], budget: int) -> list[list[str]]:
    """Keep headed source units together, with traceable context on oversized parts.

    Documents without recognizable headings retain the existing packing behavior.
    Labels are added source metadata; all original characters remain in order.
    """
    text = "\n\n".join(items)
    pages = list(re.finditer(r"(?m)^\[Page (\d+)\]", text))
    page_starts = [match.start() for match in pages]
    headings = []
    for line in re.finditer(r"(?m)^.+$", text):
        if not _is_source_heading(line.group()):
            continue
        start = line.start()
        page_index = bisect_right(page_starts, start) - 1
        # A page marker immediately before a heading belongs to the new unit.
        if page_index >= 0 and not text[pages[page_index].end():start].strip():
            start = pages[page_index].start()
        headings.append((start, line.group().strip()))
    if not headings:
        return groups_by_budget(items, budget)
    if headings[0][0] > 0:
        headings.insert(0, (0, "Document opening"))

    parts = []
    for index, (start, heading) in enumerate(headings):
        end = headings[index + 1][0] if index + 1 < len(headings) else len(text)
        first_page = bisect_right(page_starts, start) - 1
        last_page = bisect_right(page_starts, end - 1) - 1
        location = "page unavailable"
        if first_page >= 0:
            first, last = pages[first_page][1], pages[last_page][1]
            location = f"pages {first}" if first == last else f"pages {first}-{last}"
        label = f"[Source unit {index + 1}; {location}; {heading[:100]}]\n"
        size = int(budget * CHARS_PER_TOKEN) - len(label)
        if size < 1:
            raise ValueError("Map input budget cannot accommodate source context.")
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=size, chunk_overlap=0, keep_separator=True, strip_whitespace=False,
            separators=["\n\n", "\n", "; ", ". ", " ", ""],
        )
        parts.extend(label + part for part in splitter.split_text(text[start:end]))
    return groups_by_budget(parts, budget)
