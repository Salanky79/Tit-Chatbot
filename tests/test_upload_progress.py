"""Terminal JSON results, scoped access and publication order."""

import asyncio
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile

from api import documents as api
from services.documents import upload_worker
from services.documents import rag
from services.documents.summarization import SummaryResult
from tests.rag_support import MemoryRagStore, collect_upload, mock_upload_jobs


class UploadProgressTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = mock_upload_jobs(self)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = MemoryRagStore()
        for patcher in (
            patch.object(api.cfg, "UPLOAD_DIR", self.directory.name),
            patch.object(api, "get_current_user", return_value={"id": "an"}),
            patch.object(api, "get_conversation", return_value=None),
            patch.object(api, "create_or_update_conversation"),
            patch.object(rag, "delete_summary_jobs"),
            patch.object(rag, "get_vectorstore", return_value=self.store),
            patch.object(rag, "summarize_documents", return_value=SummaryResult("Document summary.")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def upload(self, thread_id="thread", project_id="", filename="report.txt", contents=b"Source facts."):
        return api.upload_document(
            Mock(), UploadFile(filename=filename, file=io.BytesIO(contents)),
            thread_id, "false", project_id,
        )

    async def test_json_result_after_publication(self):
        response, result, events = await collect_upload(self.upload())
        self.assertEqual(response.media_type, "application/json")
        self.assertEqual(events, [])
        self.assertEqual(result["status"], "completed")
        self.assertTrue(rag.search_rag("facts", "thread", "an")[0])

    async def test_partial_keeps_file_and_pending_chunks(self):
        with patch.object(rag, "summarize_documents", return_value=SummaryResult("Draft", "partial")):
            _, result, _ = await collect_upload(self.upload())
        self.assertEqual(result["status"], "partial")
        self.assertTrue(list(Path(self.directory.name).iterdir()))
        self.assertFalse(rag.search_rag("facts", "thread", "an")[0])

    async def test_personal_chat_owner_can_upload_but_other_user_cannot(self):
        with patch.object(api, "get_conversation", return_value={"user_id": "an"}):
            with patch.object(api, "get_current_user", return_value={"id": "binh"}):
                response, result, events = await collect_upload(self.upload())
            self.assertEqual(response.status_code, 403)
            self.assertFalse(result["success"])
            self.assertEqual(events, [])
            self.assertEqual(list(Path(self.directory.name).iterdir()), [])
            _, result, _ = await collect_upload(self.upload())
            self.assertEqual(result["status"], "completed")

    async def test_image_skips_document_stages(self):
        contents = b"RIFF\x24\x00\x00\x00WEBPVP8 \x18\x00\x00\x00\x00\x00\x00\x00"
        with patch.object(api, "add_image_to_rag", return_value={"filename": "photo.webp"}):
            _, result, events = await collect_upload(self.upload(filename="photo.webp", contents=contents))
        self.assertEqual(events, [])
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["document_id"])

    async def test_project_registration_precedes_publication(self):
        def register(*args):
            self.assertFalse(rag.search_rag("facts", "thread", "binh", project_id="project")[0])

        with patch.object(api, "get_project", return_value={"id": "project"}), \
                patch.object(api, "get_membership", return_value={"role": "editor"}), \
                patch.object(api, "can_edit_project", return_value=True), \
                patch.object(upload_worker, "register_project_file", side_effect=register):
            _, result, events = await collect_upload(self.upload(project_id="project"))
        self.assertEqual(events, [])
        self.assertEqual(result["status"], "completed")
        self.assertTrue(rag.search_rag("facts", "thread", "binh", project_id="project")[0])

    async def test_http_endpoint_returns_json_and_validation_errors_remain_json(self):
        app = FastAPI()
        app.include_router(api.router, prefix="/api")

        def request():
            with TestClient(app) as client:
                denied = client.post("/api/upload", data={"thread_id": "thread"},
                                     files={"file": ("unsupported.exe", b"no")})
                self.assertEqual(denied.status_code, 400)
                self.assertFalse(denied.json()["success"])
                response = client.post("/api/upload", data={"thread_id": "thread"},
                                       files={"file": ("report.txt", b"Source facts.")})
                self.assertEqual(response.headers["content-type"], "application/json")
                self.assertEqual(response.json()["status"], "completed")

        await asyncio.to_thread(request)
