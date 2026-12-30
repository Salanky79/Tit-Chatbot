"""Benchmark-only probes; all patches restored, including on exceptions."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import math
from threading import Lock
from time import perf_counter
from unittest.mock import patch


def elapsed_ms(start: float) -> float:
    return (perf_counter() - start) * 1000


def known_usage(response) -> dict | None:
    from utils.usage_logging import extract_token_usage

    usage = getattr(response, "usage_metadata", None)
    raw = (getattr(response, "response_metadata", None) or {}).get("token_usage")
    if not ((isinstance(usage, dict) and "input_tokens" in usage and "output_tokens" in usage)
            or (isinstance(raw, dict) and "prompt_tokens" in raw and "completion_tokens" in raw)):
        return None
    return extract_token_usage(response)


def load_prices(path) -> dict:
    import json

    if path is None:
        return {}
    table = json.loads(path.read_text(encoding="utf-8"))
    if not table.get("as_of") or not table.get("source"):
        raise ValueError("Prices require as_of and source")
    for rates in table["models"].values():
        for key in ("input_per_million_usd", "output_per_million_usd"):
            value = rates[key]
            if value is not None and (isinstance(value, bool) or not math.isfinite(value) or value < 0):
                raise ValueError("Price must be non-negative finite or null")
    return table


def price_call(model: str, usage: dict | None, prices: dict) -> float | None:
    rates = prices.get("models", {}).get(model)
    if usage is None or not rates or any(rates.get(key) is None for key in
            ("input_per_million_usd", "output_per_million_usd")):
        return None
    return (usage["prompt_tokens"] * rates["input_per_million_usd"]
            + usage["completion_tokens"] * rates["output_per_million_usd"]) / 1_000_000


def total_cost(calls: list[dict]) -> float | None:
    # No provider calls = zero provider cost; failed/missing usage = unknown.
    return None if any(call["cost_usd"] is None for call in calls) else sum(
        call["cost_usd"] for call in calls)


@dataclass
class CallRecorder:
    prices: dict = field(default_factory=dict)
    calls: list[dict] = field(default_factory=list)
    stage: str = "initializing"
    lock: Lock = field(default_factory=Lock)

    @contextmanager
    def record_openai(self):
        """Observe raw messages before structured-output parsers discard usage.

        Counts LangChain _generate attempts, including model failover. SDK-level
        retries are not visible; never claim these are wire-request counts.
        The process must be dedicated to this sequential benchmark.
        """
        from langchain_openai import ChatOpenAI

        original = ChatOpenAI._generate
        recorder = self

        def generate(client, *args, **kwargs):
            start = perf_counter()
            row = {"stage": recorder.stage, "model": client.model_name,
                   "usage": None, "cost_usd": None, "status": "error"}
            try:
                result = original(client, *args, **kwargs)
                message = result.generations[0].message
                row["usage"] = known_usage(message)
                row["cost_usd"] = price_call(client.model_name, row["usage"], recorder.prices)
                row["status"] = "ok"
                return result
            except Exception as exc:
                row["error_type"] = type(exc).__name__
                raise
            finally:
                row["elapsed_ms"] = elapsed_ms(start)
                with recorder.lock:
                    recorder.calls.append(row)

        with patch.object(ChatOpenAI, "_generate", generate):
            yield self


def record_type(where: dict) -> str | None:
    if "record_type" in where:
        return where["record_type"]
    return next((kind for item in where.get("$and", []) if (kind := record_type(item))), None)


def document_group(where: dict):
    value = where.get("document_id")
    if isinstance(value, dict) and "$in" in value:
        return tuple(value["$in"])
    return next((group for item in where.get("$and", [])
                 if (group := document_group(item)) is not None), None)


@dataclass
class RetrievalTrace:
    query_embedding_ms: float = 0
    summary_io_cosine_ms: float = 0
    chunk_io_cosine_ms: float = 0
    summary_rows: int = 0
    chunk_rows: int = 0
    collection_get_calls: int = 0
    selected_count: int = 0
    groups: list = field(default_factory=list)
    phase: str = "chunk"

    def result(self) -> dict:
        return {"query_embedding_ms": self.query_embedding_ms,
                "summary_io_cosine_ms": self.summary_io_cosine_ms,
                "chunk_io_cosine_ms": self.chunk_io_cosine_ms,
                "summary_rows": self.summary_rows, "chunk_rows": self.chunk_rows,
                "collection_get_calls": self.collection_get_calls,
                "chunk_scan_passes": len(self.groups),
                "fallback": bool(self.summary_rows and (not self.selected_count or len(self.groups) > 1))}

    @contextmanager
    def observe(self, rag, store):
        trace = self
        collection = store._collection
        original_score = rag.cosine_score

        class Collection:
            def get(self, **kwargs):
                kind = record_type(kwargs.get("where", {})) or "chunk"
                trace.phase = kind
                start = perf_counter()
                rows = collection.get(**kwargs)
                duration = elapsed_ms(start)
                trace.collection_get_calls += 1
                count = len(rows.get("ids", []))
                if kind == "summary":
                    trace.summary_io_cosine_ms += duration
                    trace.summary_rows += count
                else:
                    trace.chunk_io_cosine_ms += duration
                    trace.chunk_rows += count
                    group = document_group(kwargs.get("where", {}))
                    if group is not None and (not trace.groups or trace.groups[-1] != group):
                        trace.groups.append(group)
                return rows

            def __getattr__(self, name):
                return getattr(collection, name)

        class Embeddings:
            def embed_query(self, query):
                start = perf_counter()
                try:
                    return store.embeddings.embed_query(query)
                finally:
                    trace.query_embedding_ms += elapsed_ms(start)

            def __getattr__(self, name):
                return getattr(store.embeddings, name)

        class Store:
            _collection = Collection()
            embeddings = Embeddings()

            def __getattr__(self, name):
                return getattr(store, name)

        def score(query, vector):
            start = perf_counter()
            value = original_score(query, vector)
            if trace.phase == "summary":
                trace.summary_io_cosine_ms += elapsed_ms(start)
                if value >= rag.cfg.RAG_DOCUMENT_THRESHOLD:
                    trace.selected_count += 1
            else:
                trace.chunk_io_cosine_ms += elapsed_ms(start)
            return value

        with patch.object(rag, "get_vectorstore", return_value=Store()), \
                patch.object(rag, "cosine_score", score):
            yield
