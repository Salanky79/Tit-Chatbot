"""A scans scoped chunks; B delegates unchanged to production search_rag."""

from __future__ import annotations

from time import perf_counter
from unittest.mock import patch

import numpy as np
from langchain_core.documents import Document

from .instrumentation import elapsed_ms


def scoped_chunks(rag, query: str, thread_id: str, user_id: str | None,
                  ready_ids: set[str], project_id: str | None = None,
                  current_chat_only: bool = False):
    """A uses the run's finalized document registry, without summary vectors.

    Scope selection/order and first-scope-with-matches match production. This
    helper receives already-authorized project scope, just as search_rag does.
    """
    if not query.strip():
        return [], False
    store = rag.get_vectorstore()
    vector = np.asarray(store.embeddings.embed_query(query), dtype=np.float32)
    if vector.ndim != 1 or not np.isfinite(vector).all() or not np.linalg.norm(vector):
        raise ValueError("The embedding model returned an invalid query vector.")
    for scope, cross_thread in rag._scope_candidates(thread_id, user_id, project_id, current_chat_only):
        if not ready_ids:
            break
        where = rag.where_all(scope, {"record_type": "chunk"},
                              {"document_id": {"$in": sorted(ready_ids)}})
        matches = []
        for row in rag.iter_records(store._collection, where, ["embeddings", "metadatas", "documents"]):
            score = rag.cosine_score(vector, row["embeddings"])
            if score >= rag.cfg.RAG_CHUNK_THRESHOLD:
                matches.append((score, Document(id=row["id"], page_content=row["documents"],
                                               metadata=row["metadatas"])))
        if matches:
            matches.sort(key=lambda item: (-item[0], item[1].id))
            return [doc for _, doc in matches], cross_thread
    return [], False


def index_pipeline(rag, store, documents: list[dict], data_dir, thread_id: str,
                   variant: str, recorder) -> dict:
    """Measure independent ingestion; A never creates a dummy summary vector."""
    result = {"variant": variant, "documents": [], "ready_ids": []}
    start = perf_counter()
    call_start = len(recorder.calls)
    with patch.object(rag, "get_vectorstore", return_value=store):
        for entry in documents:
            doc_id = entry["document_id"]
            path = str(data_dir / entry["filename"])
            recorder.stage = f"index:{variant}:{doc_id}"
            doc_start = perf_counter()
            if variant == "B":
                info = rag.add_document_to_rag(path, thread_id, document_id=doc_id)
                if info["summary_status"] != "completed":
                    raise RuntimeError(f"Incomplete summary for {doc_id}; refusing unequal corpora")
            else:
                raw = rag._load_documents(path, thread_id)
                base = rag._base_metadata(path, thread_id, None, None, doc_id, "chunk")
                for doc in raw:
                    doc.metadata = {**base, "page": doc.metadata.get("page", 1)}
                chunks = rag._split_documents(raw)
                if not chunks:
                    raise ValueError(f"No chunks: {doc_id}")
                for offset in range(0, len(chunks), rag.cfg.RAG_SCAN_BATCH_SIZE):
                    store.add_documents(chunks[offset:offset + rag.cfg.RAG_SCAN_BATCH_SIZE])
                info = {"chunks": len(chunks)}
            result["ready_ids"].append(doc_id)
            result["documents"].append({"document_id": doc_id, "chunks": info["chunks"],
                                        "elapsed_ms": elapsed_ms(doc_start)})
    result["elapsed_ms"] = elapsed_ms(start)
    result["calls"] = recorder.calls[call_start:]
    result["records"] = store._collection.count()
    return result


def retrieve(variant, rag, query, thread_id, ready_ids):
    if variant == "B":
        return rag.search_rag(query, thread_id)
    return scoped_chunks(rag, query, thread_id, None, ready_ids)
