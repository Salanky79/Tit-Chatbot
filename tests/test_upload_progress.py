"""Upload stages, terminal results, isolation and disconnect lifecycle."""

import asyncio
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile

from api import documents as api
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
            patch.object(api, "delete_summary_jobs"),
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

    async def test_completed_upload_streams_stages_and_one_result_after_publication(self):
        response, result, events = await collect_upload(self.upload())
        self.assertEqual(response.media_type, "text/event-stream")
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        self.assertEqual([e["stage"] for e in events if "stage" in e],
                         ["saving", "extracting", "chunking", "summarizing", "indexing", "publishing"])
        self.assertEqual(sum("result" in e for e in events), 1)
        self.assertEqual(result["status"], "completed")
        self.assertEqual([e["percent"] for e in events if "stage" in e], [0, 10, 25, 30, 75, 98])
        self.assertEqual(result["percent"], 100)
        self.assertTrue(self.store._collection.get(where={"record_type": "summary"},
                                                  include=["metadatas"])["metadatas"][0]["ready"])

    async def test_stage_percent_is_read_from_config(self):
        with patch.dict(api.cfg.RAG_UPLOAD_STAGE_PERCENT, {"summarizing": 42}):
            _, result, events = await collect_upload(self.upload())
        self.assertIn({"stage": "summarizing", "percent": 42}, events)
        self.assertEqual(result["percent"], 100)

    async def test_partial_upload_keeps_file_and_chunks_without_publishing(self):
        with patch.object(rag, "summarize_documents", return_value=SummaryResult("Saved draft.", "partial")):
            _, result, events = await collect_upload(self.upload())
        self.assertEqual(result["status"], "partial")
        self.assertNotIn("percent", result)  # The UI keeps the last stage's percent.
        self.assertNotIn("publishing", [e.get("stage") for e in events])
        self.assertEqual(len(list(Path(self.directory.name).iterdir())), 1)
        self.assertEqual(rag.search_rag("facts", "thread", "an"), ([], False))
        self.assertTrue(rag.get_document_chunks(result["source"], "thread", "an"))

    async def test_failure_ends_with_error_and_keeps_resumable_file(self):
        with patch.object(api, "publish_document", side_effect=RuntimeError("publish failed")):
            response, result, events = await collect_upload(self.upload())
        self.assertEqual(response.status_code, 200)  # Headers were already streamed.
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "error")
        self.assertNotIn("percent", result)
        self.assertEqual(events[-1], {"result": result})
        self.assertGreater(self.store._collection.count(), 0)
        self.assertEqual(len(list(Path(self.directory.name).iterdir())), 1)
        self.assertEqual(rag.search_rag("facts", "thread", "an"), ([], False))

    async def test_stage_and_heartbeat_arrive_while_summary_is_still_running(self):
        release = threading.Event()

        def summarize(*args, **kwargs):
            if not release.wait(5):
                raise RuntimeError("test did not release summary")
            return SummaryResult("Finished summary.")

        with patch.object(rag, "summarize_documents", side_effect=summarize), \
                patch.object(api, "_UPLOAD_HEARTBEAT_SECONDS", 0.01):
            response = await self.upload()
            stream = response.body_iterator
            try:
                for stage in ("saving", "extracting", "chunking", "summarizing"):
                    part = await asyncio.wait_for(anext(stream), 3)
                    self.assertEqual(json.loads(part[5:]), {
                        "stage": stage, "percent": api.cfg.RAG_UPLOAD_STAGE_PERCENT[stage],
                    })
                self.assertEqual(await anext(stream), ": keep-alive\n\n")
                self.assertEqual(self.store._collection.count(), 0)
            finally:
                release.set()
                remaining = [part async for part in stream]
            self.assertIn('"completed"', remaining[-1])

    async def test_disconnect_allows_started_upload_to_finish(self):
        release = threading.Event()

        def summarize(*args, **kwargs):
            if not release.wait(5):
                raise RuntimeError("test did not release summary")
            return SummaryResult("Finished after disconnect.")

        with patch.object(rag, "summarize_documents", side_effect=summarize):
            response = await self.upload()
            stream = response.body_iterator
            try:
                for _ in range(4):
                    await asyncio.wait_for(anext(stream), 3)
                tasks = list(api._upload_tasks)
                await stream.aclose()
                self.assertTrue(tasks)
            finally:
                release.set()
                await asyncio.gather(*list(api._upload_tasks))
        self.assertTrue(rag.search_rag("facts", "thread", "an")[0])
        self.assertFalse(api._upload_tasks)

    async def test_two_uploads_have_separate_event_queues(self):
        def process(*, file_id, on_stage, upload_job=None):
            on_stage("saving" if file_id == "an-upload" else "indexing")
            return {"success": True, "status": "completed", "document_id": file_id}

        async def read(file_id):
            return [json.loads(part[5:]) async for part in api.rag_generator(file_id=file_id)
                    if part.startswith("data:")]

        with patch.object(api, "_run_rag_upload", side_effect=process):
            an, binh = await asyncio.gather(read("an-upload"), read("binh-upload"))
        self.assertEqual(an[0], {"stage": "saving", "percent": 0})
        self.assertEqual(binh[0], {"stage": "indexing", "percent": 75})
        self.assertEqual(an[-1]["result"]["document_id"], "an-upload")
        self.assertEqual(binh[-1]["result"]["document_id"], "binh-upload")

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
        self.assertEqual([e["stage"] for e in events if "stage" in e], ["saving", "indexing"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["percent"], 100)
        self.assertTrue(result["document_id"])

    async def test_project_registration_precedes_publication(self):
        def register(*args):
            self.assertFalse(rag.search_rag("facts", "thread", "binh", project_id="project")[0])

        with patch.object(api, "get_project", return_value={"id": "project"}), \
                patch.object(api, "get_membership", return_value={"role": "editor"}), \
                patch.object(api, "can_edit_project", return_value=True), \
                patch.object(api, "register_project_file", side_effect=register):
            _, result, events = await collect_upload(self.upload(project_id="project"))
        self.assertEqual([e.get("stage") for e in events][-3:-1], ["registering", "publishing"])
        self.assertEqual(result["status"], "completed")
        self.assertIn({"stage": "registering", "percent": 95}, events)
        self.assertTrue(rag.search_rag("facts", "thread", "binh", project_id="project")[0])

    async def test_http_endpoint_returns_sse_and_validation_errors_remain_json(self):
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
                self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
                events = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]
                self.assertEqual(events[0], {"stage": "saving", "percent": 0})
                self.assertEqual(events[-1]["result"]["status"], "completed")

        await asyncio.to_thread(request)
