"""Byte identity, concurrent uploads and explicit retries reuse summary jobs."""

import asyncio
import io
import json
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from bson import ObjectId
from starlette.datastructures import UploadFile

from api import documents as api
from services.documents import ingestion, rag, summarization, summary_jobs, upload_jobs
from storage import conversations
from tests.rag_support import MemoryRagStore, collect_upload, mock_upload_jobs


class UploadIdempotencyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = mock_upload_jobs(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = MemoryRagStore()
        self.an, self.binh = str(ObjectId()), str(ObjectId())
        self.user = {"id": self.an}
        self.invoke = Mock(return_value="A complete summary of the file.")
        for patcher in (
            patch.object(summary_jobs, "get_collection", side_effect=self.db.get_collection),
            patch.object(conversations, "get_collection", side_effect=self.db.get_collection),
            patch.object(api, "get_current_user", side_effect=lambda _: self.user),
            patch.object(api.cfg, "UPLOAD_DIR", self.tmp.name),
            patch.object(rag, "get_vectorstore", return_value=self.store),
            patch.object(summarization, "_build_summary_model", return_value=object()),
            patch.object(summarization, "_invoke", self.invoke),
        ):
            self.enterContext(patcher)
        summary_jobs.ensure_summary_indexes.cache_clear()
        self.addCleanup(summary_jobs.ensure_summary_indexes.cache_clear)

    def request(self, contents=b"Original document source.", filename="report.txt", thread="chat", project=""):
        return api.upload_document(Mock(), UploadFile(filename=filename, file=io.BytesIO(contents)),
                                   thread, "false", project)

    async def upload(self, *args, **kwargs):
        return (await collect_upload(self.request(*args, **kwargs)))[1]

    async def test_reselecting_same_file_returns_same_document_without_rag_or_llm(self):
        first = await self.upload()
        records = self.store._collection.count()
        with patch.object(rag, "add_document_to_rag", side_effect=AssertionError("duplicate ingestion")):
            second = await self.upload()
        self.assertEqual(first, second)
        self.assertEqual(self.invoke.call_count, 1)
        self.assertEqual(self.store._collection.count(), records)
        self.assertEqual(self.db.job_reloading.count_documents({}), 1)
        self.assertEqual(self.db.summary_jobs.count_documents({}), 1)
        self.assertEqual(len(list(Path(self.tmp.name).iterdir())), 1)

    async def test_content_name_and_chat_are_part_of_identity(self):
        results = [await self.upload(), await self.upload(b"Changed content."),
                   await self.upload(filename="renamed.txt"), await self.upload(thread="another-chat")]
        self.assertEqual(len({result["document_id"] for result in results}), 4)

    async def test_concurrent_requests_join_one_job(self):
        entered, release = threading.Event(), threading.Event()
        def summarize(*args, **kwargs):
            entered.set()
            release.wait(5)
            return "One result."
        self.invoke.side_effect = summarize
        first = asyncio.create_task(self.request())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            second = asyncio.create_task(self.request())
            await asyncio.sleep(0.1)
            self.assertEqual(self.db.job_reloading.count_documents({}), 1)
        finally:
            release.set()
        results = [json.loads(response.body) for response in await asyncio.gather(first, second)]
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["status"], "completed")
        self.assertEqual(self.invoke.call_count, 1)

    async def test_retry_after_written_rows_reuses_summary_and_deduplicates_chroma(self):
        original = self.store._collection.upsert
        def fail_after_write(**kwargs):
            original(**kwargs)
            raise RuntimeError("index interrupted after write")
        with patch.object(self.store._collection, "upsert", side_effect=fail_after_write):
            first = await self.upload()
        count = self.store._collection.count()
        self.assertEqual(first["status"], "error")
        self.assertTrue(self.db.summary_jobs.find_one()["final_summary"])
        second = await self.upload()
        self.assertEqual(first["document_id"], second["document_id"])
        self.assertEqual(second["status"], "completed")
        self.assertEqual(self.store._collection.count(), count)
        self.assertEqual(self.invoke.call_count, 1)

    async def interrupted_job(self):
        with patch.object(rag, "get_vectorstore", side_effect=RuntimeError("interrupted before indexing")):
            first = await self.upload()
        self.db.job_reloading.update_one({"document_id": first["document_id"]}, {"$set": {
            "status": "running", "worker_token": "dead-process", "result": None,
            "lease_until": upload_jobs.now() - timedelta(seconds=1),
        }})
        return first["document_id"]

    async def test_expired_worker_is_retried_only_when_the_file_is_sent_again(self):
        document_id = await self.interrupted_job()
        self.assertEqual(self.db.job_reloading.find_one()["status"], "running")
        result = await self.upload()
        self.assertEqual(result["document_id"], document_id)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.db.summary_jobs.count_documents({}), 1)
        self.assertEqual(self.invoke.call_count, 1)

    async def test_reupload_restores_missing_file_using_the_same_id_and_cached_summary(self):
        document_id = await self.interrupted_job()
        Path(self.db.job_reloading.find_one()["file_path"]).unlink()
        result = await self.upload()
        self.assertEqual(result["document_id"], document_id)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.invoke.call_count, 1)

    async def test_expired_identity_is_not_reused_before_mongodb_ttl_sweep(self):
        context = {"user_id": self.an, "thread_id": "chat", "expires_at": upload_jobs.now() + timedelta(days=1)}
        old = upload_jobs.open_upload(context, "a.txt", "digest")
        self.db.job_reloading.update_one({"_id": old["_id"]}, {"$set": {
            "expires_at": upload_jobs.now() - timedelta(seconds=1)}})
        self.assertIsNone(upload_jobs.get_upload(old["document_id"]))
        context["expires_at"] = upload_jobs.now() + timedelta(days=1)
        new = upload_jobs.open_upload(context, "a.txt", "digest")
        self.assertNotEqual(old["document_id"], new["document_id"])
        self.assertEqual(self.db.job_reloading.count_documents({}), 1)

    async def test_moving_chat_revokes_pending_worker_before_any_chroma_record_exists(self):
        job = upload_jobs.open_upload({"user_id": self.an, "thread_id": "chat"}, "a.txt", "digest")
        old = upload_jobs.claim_upload(job["document_id"])
        self.assertEqual(rag.migrate_thread_documents_to_project("chat", "project"), [])
        current = upload_jobs.get_upload(job["document_id"])
        self.assertEqual((current["status"], current["project_id"]), ("queued", "project"))
        with self.assertRaises(upload_jobs.UploadOwnershipLost):
            upload_jobs.assert_owner(old)

    async def test_live_lease_is_not_stolen_and_stale_worker_cannot_commit(self):
        job = upload_jobs.open_upload({"user_id": self.an, "thread_id": "chat"}, "a.txt", "digest")
        old = upload_jobs.claim_upload(job["document_id"])
        self.assertIsNone(upload_jobs.claim_upload(job["document_id"], retry=True))
        self.db.job_reloading.update_one({"_id": job["_id"]}, {"$set": {
            "lease_until": upload_jobs.now() - timedelta(seconds=1)}})
        new = upload_jobs.claim_upload(job["document_id"])
        with self.assertRaises(upload_jobs.UploadOwnershipLost):
            upload_jobs.assert_owner(old)
        with self.assertRaises(upload_jobs.UploadOwnershipLost):
            upload_jobs.finish_upload(old, {"success": True, "status": "completed"})
        self.assertEqual(self.db.job_reloading.find_one()["worker_token"], new["worker_token"])

    async def test_binh_cannot_reuse_an_private_upload_in_same_chat(self):
        first = await self.upload()
        self.user = {"id": self.binh}
        with patch.object(upload_jobs, "content_digest", side_effect=AssertionError("ran before authorization")):
            response = await self.request()
        self.assertEqual(response.status_code, 403)

    async def test_shared_chat_two_uploaders_have_separate_identity(self):
        with patch.object(api, "get_project", return_value={"id": "p"}), \
                patch.object(api, "get_membership", return_value={"role": "editor"}), \
                patch.object(api, "can_edit_project", return_value=True), \
                patch.object(api, "_can_access_conversation", return_value=True), \
                patch.object(ingestion, "register_project_file"):
            # Use a valid ObjectId for the conversation's project scope.
            project = str(ObjectId())
            a = await self.upload(project=project)
            self.user = {"id": self.binh}
            b = await self.upload(project=project)
            self.assertNotEqual(a["document_id"], b["document_id"])
            self.assertEqual(self.db.job_reloading.count_documents({}), 2)
            self.assertEqual({job["user_id"] for job in self.db.job_reloading.find()}, {self.an, self.binh})

    async def test_deletion_revokes_worker_and_removes_identity_even_before_indexing(self):
        entered, release = threading.Event(), threading.Event()
        def summarize(*args, **kwargs):
            entered.set()
            release.wait(5)
            return "late result"
        self.invoke.side_effect = summarize
        request = asyncio.create_task(self.request())
        self.assertTrue(await asyncio.to_thread(entered.wait, 3))
        try:
            await asyncio.to_thread(rag.delete_thread_documents, "chat")
        finally:
            release.set()
        await request
        self.assertEqual(self.db.job_reloading.count_documents({}), 0)
        self.assertEqual(self.store._collection.count(), 0)
        self.assertEqual(self.db.summary_jobs.count_documents({}), 0)

    async def test_deletion_does_not_wait_for_embedding_and_late_vectors_are_rejected(self):
        entered, release = threading.Event(), threading.Event()
        def embed(texts):
            entered.set()
            release.wait(5)
            return [[1.0, 0.0, 0.0] for _ in texts]
        with patch.object(self.store.embeddings, "embed_documents", side_effect=embed):
            request = asyncio.create_task(self.request())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                await asyncio.wait_for(asyncio.to_thread(rag.delete_thread_documents, "chat"), timeout=1)
            finally:
                release.set()
            await request
        self.assertEqual(self.db.job_reloading.count_documents({}), 0)
        self.assertEqual(self.store._collection.count(), 0)

