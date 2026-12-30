"""JSON uploads, queue handoff and request-independent processing."""

import asyncio
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile

from api import documents as api
from services.documents import ingestion, rag, upload_jobs
from services.documents.summarization import SummaryResult
from services.documents.upload_dispatcher import QueueUnavailable
from storage import conversations
from tests.rag_support import MemoryRagStore, collect_upload, mock_upload_jobs


class UploadProgressTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = mock_upload_jobs(self)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = MemoryRagStore()
        self.user_id = str(ObjectId())
        for patcher in (
            patch.object(api.cfg, "UPLOAD_DIR", self.directory.name),
            patch.object(api, "get_current_user", return_value={"id": self.user_id}),
            patch.object(conversations, "get_collection", side_effect=self.db.get_collection),
            patch.object(rag, "delete_summary_jobs"),
            patch.object(rag, "get_vectorstore", return_value=self.store),
            patch.object(rag, "summarize_documents", return_value=SummaryResult("Document summary.")),
        ):
            self.enterContext(patcher)

    def upload(self, thread_id="thread", project_id="", filename="report.txt", contents=b"Source facts."):
        return api.upload_document(Mock(), UploadFile(filename=filename, file=io.BytesIO(contents)),
                                   thread_id, "false", project_id)

    async def test_completed_upload_returns_json_after_publication(self):
        response, result, events = await collect_upload(self.upload())
        self.assertEqual(response.media_type, "application/json")
        self.assertEqual(events, [])
        self.assertEqual(result["status"], "completed")
        self.assertTrue(self.store._collection.get(where={"record_type": "summary"},
                                                  include=["metadatas"])["metadatas"][0]["ready"])

    async def test_partial_upload_retains_file_and_unpublished_chunks(self):
        with patch.object(rag, "summarize_documents", return_value=SummaryResult("Draft", status="partial")):
            _, result, _ = await collect_upload(self.upload())
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(list(Path(self.directory.name).iterdir())), 1)
        self.assertGreater(self.store._collection.count(), 0)
        self.assertFalse(self.store._collection.get(where={"record_type": "summary"},
                                                   include=["metadatas"])["metadatas"][0]["ready"])

    async def test_failure_keeps_resumable_file_and_error(self):
        with patch.object(rag, "summarize_documents", side_effect=RuntimeError("model failed")):
            _, result, _ = await collect_upload(self.upload())
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.db.job_reloading.find_one()["error"], "model failed")
        self.assertEqual(len(list(Path(self.directory.name).iterdir())), 1)

    async def test_queue_outage_returns_accepted_with_a_durable_queued_job(self):
        with patch.object(api, "send_upload", side_effect=QueueUnavailable("offline")):
            response, result, _ = await collect_upload(self.upload())
        self.assertEqual(response.status_code, 202)
        self.assertEqual(result["status"], "accepted")
        job = self.db.job_reloading.find_one()
        self.assertEqual(job["status"], "queued")
        self.assertTrue(Path(job["file_path"]).is_file())
        _, retried, _ = await collect_upload(self.upload())
        self.assertEqual(retried["document_id"], result["document_id"])
        self.assertEqual(retried["status"], "completed")

    async def test_disconnect_does_not_cancel_the_worker(self):
        entered, release = threading.Event(), threading.Event()
        def summarize(*args, **kwargs):
            entered.set()
            release.wait(5)
            return SummaryResult("Completed after disconnect.")
        with patch.object(rag, "summarize_documents", side_effect=summarize):
            request = asyncio.create_task(self.upload())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request
            finally:
                release.set()
            for _ in range(100):
                if self.db.job_reloading.find_one()["status"] == "completed":
                    break
                await asyncio.sleep(0.02)
        self.assertEqual(self.db.job_reloading.find_one()["status"], "completed")

    async def test_project_registration_precedes_publication(self):
        project = str(ObjectId())
        def register(*args):
            rows = self.store._collection.get(where={"record_type": "summary"}, include=["metadatas"])
            self.assertFalse(rows["metadatas"][0]["ready"])
        with patch.object(api, "get_project", return_value={"id": project}), \
                patch.object(api, "get_membership", return_value={"role": "editor"}), \
                patch.object(api, "can_edit_project", return_value=True), \
                patch.object(ingestion, "register_project_file", side_effect=register) as registered:
            _, result, _ = await collect_upload(self.upload(project_id=project))
        self.assertEqual(result["status"], "completed")
        registered.assert_called_once()

    async def test_personal_chat_owner_can_upload_but_another_user_cannot(self):
        _, first, _ = await collect_upload(self.upload())
        with patch.object(api, "get_current_user", return_value={"id": str(ObjectId())}):
            response = await self.upload()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.db.job_reloading.count_documents({}), 1)
        self.assertTrue(upload_jobs.get_upload(first["document_id"]))

    async def test_account_revoked_during_handoff_cannot_create_a_job(self):
        with patch.object(api, "get_current_user", side_effect=[{"id": self.user_id}, None]):
            response = await self.upload()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.db.job_reloading.count_documents({}), 0)

    def test_http_endpoint_returns_json_and_validation_errors(self):
        app = FastAPI()
        app.include_router(api.router, prefix="/api")
        with TestClient(app) as client:
            response = client.post("/api/upload", data={"thread_id": "http"},
                                   files={"file": ("doc.txt", b"source", "text/plain")})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "completed")
            invalid = client.post("/api/upload", data={"thread_id": "http"},
                                  files={"file": ("doc.exe", b"source")})
            self.assertEqual(invalid.status_code, 400)
