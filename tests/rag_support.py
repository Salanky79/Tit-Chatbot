"""Real in-memory Chroma with inexpensive, controllable embedding vectors."""

import math
import json
from uuid import uuid4

from chromadb import EphemeralClient
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings


async def upload_result(*args, **kwargs):
    """Consume SSE in the upload's loop and expose its business outcome to tests.

    Status codes here normalize terminal outcomes for existing ingestion assertions;
    the actual streaming HTTP response remains 200, covered by upload progress tests.
    """
    from api.documents import upload_document
    from fastapi.responses import JSONResponse, StreamingResponse

    response = await upload_document(*args, **kwargs)
    if not isinstance(response, StreamingResponse):
        return response
    terminal = None
    async for frame in response.body_iterator:
        if not frame.startswith("data: "):
            continue
        event = json.loads(frame[6:])
        for kind in ("upload_complete", "upload_partial", "upload_error"):
            if kind in event:
                terminal = (kind, event[kind])
    if terminal is None:
        raise AssertionError("Upload stream ended without a terminal event")
    kind, result = terminal
    status = 500 if kind == "upload_error" else 202 if kind == "upload_partial" else 200
    return JSONResponse(result, status_code=status)


class FixedEmbeddings(Embeddings):
    def embed_documents(self, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]

    def embed_query(self, text):
        return [1.0, 0.0, 0.0]


class CountingCollection:
    def __init__(self, collection, calls):
        self.collection = collection
        self.calls = calls

    def get(self, **kwargs):
        self.calls.append(kwargs)
        return self.collection.get(**kwargs)

    def __getattr__(self, name):
        return getattr(self.collection, name)


class MemoryRagStore:
    def __init__(self):
        self.add_calls = []
        self.read_calls = []
        self._store = Chroma(client=EphemeralClient(), collection_name=f"test-{uuid4()}",
                             embedding_function=FixedEmbeddings())
        self._collection = CountingCollection(self._store._collection, self.read_calls)
        self.embeddings = self._store.embeddings

    def add_documents(self, documents, **kwargs):
        self.add_calls.append((documents, kwargs))
        return self._store.add_documents(documents, **kwargs)

    def seed(self, document_id="doc", source="file.pdf", thread_id="thread", user_id="user",
             project_id="", chunks=None, summary_score=1.0, chunk_scores=None, ready=True,
             file_path="/unused/file.pdf"):
        chunks = ["found"] if chunks is None else chunks
        scores = [1.0] * len(chunks) if chunk_scores is None else chunk_scores
        base = dict(document_id=document_id, source=source, thread_id=thread_id,
                    user_id=user_id, project_id=project_id, file_path=file_path,
                    uploaded_at="2026-12-05T00:00:00+00:00")
        metadata = [{**base, "record_type": "summary", "ready": ready}]
        metadata += [{**base, "record_type": "chunk", "page": 1, "start_index": i * 100}
                     for i in range(len(chunks))]
        def vector(score):
            return [score, math.sqrt(max(0.0, 1 - score * score)), 0.0]
        self._store._collection.add(
            ids=[str(uuid4()) for _ in metadata],
            documents=["document summary", *chunks], metadatas=metadata,
            embeddings=[vector(summary_score), *[vector(s) for s in scores]],
        )
