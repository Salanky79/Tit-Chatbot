"""Shared encoder initialization and memory persistence/scope regression tests."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

import mongomock
from bson import ObjectId

import config as cfg
from services.documents import rag
from services.llm import rag_embeddings
from storage import memories


def make_backend():
    backend = Mock()
    backend._client = SimpleNamespace(
        max_seq_length=8192,
        tokenizer=SimpleNamespace(encode=lambda text, **kwargs: list(range(len(text) + 2))),
    )

    def vector(text):
        result = [0.0] * 1024
        index = 0 if "math" in text.lower() else 1 if "physics" in text.lower() else 2
        result[index] = 1.0
        return result

    backend.embed_query.side_effect = vector
    return backend


class SharedEmbeddingLoaderTests(unittest.TestCase):
    def test_memory_first_and_rag_reuse_one_configured_encoder(self):
        backend = make_backend()
        with patch.object(rag_embeddings, "_embeddings", None), \
                patch("langchain_huggingface.HuggingFaceEmbeddings", return_value=backend) as factory:
            vector = memories._generate_embedding("  math fact  ")
            self.assertEqual(len(vector), 1024)
            self.assertIs(rag.get_embeddings(), rag_embeddings.get_embeddings())
            self.assertIs(rag.get_embeddings().backend, backend)
        factory.assert_called_once_with(
            model_name=cfg.EMBEDDING_MODEL, cache_folder=cfg.EMBEDDING_CACHE_DIR,
            encode_kwargs={"normalize_embeddings": True, "batch_size": cfg.EMBEDDING_BATCH_SIZE},
            model_kwargs={"device": cfg.EMBEDDING_DEVICE, "revision": cfg.EMBEDDING_REVISION,
                          "local_files_only": True},
        )
        backend.embed_query.assert_called_once_with("math fact")

    def test_concurrent_callers_initialize_only_one_encoder(self):
        with patch.object(rag_embeddings, "_embeddings", None), \
                patch("langchain_huggingface.HuggingFaceEmbeddings", return_value=make_backend()) as factory:
            with ThreadPoolExecutor(max_workers=8) as pool:
                encoders = list(pool.map(lambda _: rag_embeddings.get_embeddings(), range(16)))
            self.assertTrue(all(encoder is encoders[0] for encoder in encoders))
        factory.assert_called_once()

    def test_missing_cache_downloads_the_same_model_and_revision(self):
        backend = make_backend()
        with patch.object(rag_embeddings, "_embeddings", None), \
                patch("langchain_huggingface.HuggingFaceEmbeddings", side_effect=[OSError("cache miss"), backend]) as factory:
            self.assertIs(rag_embeddings.get_embeddings().backend, backend)
        self.assertEqual(factory.call_count, 2)
        for call in factory.call_args_list:
            self.assertEqual(call.kwargs["model_name"], "BAAI/bge-m3")
            self.assertEqual(call.kwargs["model_kwargs"]["revision"], cfg.EMBEDDING_REVISION)
        self.assertTrue(factory.call_args_list[0].kwargs["model_kwargs"]["local_files_only"])
        self.assertNotIn("local_files_only", factory.call_args_list[1].kwargs["model_kwargs"])


class MemoryEmbeddingFlowTests(unittest.TestCase):
    def setUp(self):
        client = mongomock.MongoClient()
        self.addCleanup(client.close)
        self.collection = client.memory_test.long_term_memory
        self.an, self.binh, self.project = [str(ObjectId()) for _ in range(3)]
        self.backend = make_backend()
        for patcher in (
            patch.object(memories, "get_collection", return_value=self.collection),
            patch.object(memories, "get_conversation", return_value=None),
            patch.object(rag_embeddings, "_embeddings", rag_embeddings.CheckedEmbeddings(self.backend)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def save(self, text, user_id, project_id=None):
        return memories.save_memory_entry("same-chat", text, user_id=user_id, project_id=project_id)

    def test_same_chat_personal_memories_stay_isolated_for_two_users(self):
        an = self.save("An studies math", self.an)
        binh = self.save("Binh studies math", self.binh)
        for user, own, other in ((self.an, an, binh), (self.binh, binh, an)):
            with self.subTest(user=user):
                stored = self.collection.find_one({"_id": own["_id"]})
                self.assertEqual(len(stored["embedding"]), 1024)
                result = memories.get_user_memories(user, "math", allow_full_fallback=False)
                self.assertEqual(result["source"], "semantic_match")
                self.assertEqual([row["memory_id"] for row in result["memories"]], [str(own["_id"])])
                self.assertNotIn(str(other["_id"]), str(result))

    def test_update_reembeds_and_search_uses_the_new_vector(self):
        original = self.save("An studies math", self.an)
        memories.update_memory_by_id(self.an, str(original["_id"]), "An studies physics", 1)
        stored = self.collection.find_one({"_id": original["_id"]})
        self.assertEqual(stored["version"], 2)
        self.assertEqual(len(stored["embedding"]), 1024)
        self.assertEqual(stored["embedding"][1], 1.0)
        physics = memories.get_user_memories(self.an, "physics", allow_full_fallback=False)
        self.assertEqual(physics["source"], "semantic_match")
        self.assertEqual(physics["memories"][0]["memory"], "An studies physics")
        self.assertEqual(memories.get_user_memories(self.an, "math", allow_full_fallback=False)["memories"], [])

    def test_project_reads_share_project_facts_without_personal_memories(self):
        shared = self.save("Project math fact", self.an, self.project)
        private = self.save("Binh private math fact", self.binh)
        result = memories.get_user_memories(self.binh, "math", project_id=self.project, allow_full_fallback=False)
        self.assertEqual([row["memory_id"] for row in result["memories"]], [str(shared["_id"])])
        personal = memories.get_user_memories(self.binh, "math", allow_full_fallback=False)
        self.assertEqual([row["memory_id"] for row in personal["memories"]], [str(private["_id"])])
        self.assertEqual(memories.get_user_memories(self.binh, "math", project_id=str(ObjectId()))["memories"], [])

    def test_memory_does_not_silently_truncate_an_overlong_input(self):
        with self.assertLogs("storage.database", level="WARNING"):
            self.assertEqual(memories._generate_embedding("x" * 8191), [])
        self.backend.embed_query.assert_not_called()
