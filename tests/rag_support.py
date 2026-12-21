"""Real in-memory Chroma with inexpensive, controllable embedding vectors."""

import math
import json
from uuid import uuid4
from unittest.mock import patch

from chromadb import EphemeralClient
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings


def mock_upload_jobs(testcase, db=None):
    """Keep upload identity/lease tests away from the application MongoDB."""
    import mongomock
    from services.documents import upload_jobs
    if db is None:
        client = mongomock.MongoClient()
        testcase.addCleanup(client.close)
        db = client.upload_tests
    testcase.enterContext(patch.object(upload_jobs, "get_collection", side_effect=db.get_collection))
    upload_jobs.ensure_upload_indexes.cache_clear()
    testcase.addCleanup(upload_jobs.ensure_upload_indexes.cache_clear)
    return db


async def collect_upload(request):
    """Consume an upload in the same event loop that owns its worker task."""
    response = await request
    if not hasattr(response, "body_iterator"):
        return response, json.loads(response.body), []
    events = []
    async for part in response.body_iterator:
        for line in part.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    return response, events[-1]["result"], events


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
