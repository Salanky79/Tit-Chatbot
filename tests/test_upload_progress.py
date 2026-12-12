"""Upload progress transport, publication, isolation and browser lifecycle."""

import asyncio
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from starlette.datastructures import UploadFile
from starlette.requests import Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import documents as api
from services.documents import rag
from services.documents.summarization import SummaryResult


class RagWriterTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "source.txt"
        self.path.write_text("Document facts. " * 200, encoding="utf-8")
        self.store = Mock()
        self.enterContext(patch.object(rag, "get_vectorstore", return_value=self.store))
        self.enterContext(patch.object(rag, "summarize_documents", return_value=SummaryResult("A summary.")))
        self.enterContext(patch.object(rag.cfg, "RAG_SCAN_BATCH_SIZE", 2))

    def test_batches_report_only_committed_writes_and_never_complete_publication(self):
        events = []
        rag.add_document_to_rag(str(self.path), "chat", publish=False,
                                writer=lambda event: events.append((event, self.store.add_documents.call_count)))
        stages = [event["stage"] for event, _ in events]
        self.assertEqual(stages[:4], ["reading", "splitting", "summarizing", "indexing"])
        batches = [(event, writes) for event, writes in events if "completed_batches" in event]
        self.assertGreater(len(batches), 1)
        for number, (event, writes) in enumerate(batches, 1):
            self.assertEqual(event["completed_batches"], number)
            self.assertEqual(writes, number)
        percentages = [event["percent"] for event, _ in events]
        self.assertEqual(percentages, sorted(percentages))
        self.assertEqual(percentages[-1], 94)
        self.assertNotIn(100, percentages)

    def test_failed_batch_is_not_counted_and_is_rolled_back(self):
        events = []
        self.store.add_documents.side_effect = RuntimeError("write failed")
        with patch.object(rag, "discard_document_records") as discard:
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                rag.add_document_to_rag(str(self.path), "chat", document_id="one", writer=events.append)
        discard.assert_called_once_with("one")
        self.assertFalse(any("completed_batches" in event for event in events))

    def test_notification_failure_does_not_fail_ingestion(self):
        with self.assertLogs(rag.logger, level="WARNING"):
            result = rag.add_document_to_rag(str(self.path), "chat", publish=False,
                                             writer=Mock(side_effect=RuntimeError("connection lost")))
        self.assertEqual(result["summary_status"], "completed")
        self.assertGreater(self.store.add_documents.call_count, 0)


class UploadProgressTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(api.cfg, "UPLOAD_DIR", self.directory))
        self.enterContext(patch.object(api, "get_current_user", return_value={"id": "an"}))
        self.conversation = self.enterContext(patch.object(api, "get_conversation", return_value={"user_id": "an"}))
        self.enterContext(patch.object(api, "create_or_update_conversation"))
        self.publish = self.enterContext(patch.object(api, "publish_document"))
        self.discard = self.enterContext(patch.object(api, "discard_document_records"))
        self.delete_jobs = self.enterContext(patch.object(api, "delete_summary_jobs"))
        self.register = self.enterContext(patch.object(api, "register_project_file"))
        self.delete_project_file = self.enterContext(patch.object(api, "delete_project_file_record"))
        self.enterContext(patch.object(api, "get_project", return_value={"id": "project"}))
        self.enterContext(patch.object(api, "get_membership", return_value={"role": "editor"}))
        self.enterContext(patch("api.dependencies._get_project_membership_impl", return_value={"role": "editor"}))
        self.can_edit = self.enterContext(patch.object(api, "can_edit_project", return_value=True))
        self.index = self.enterContext(patch.object(api, "add_document_to_rag", side_effect=self.index_document))

    @staticmethod
    def index_document(*, writer=None, **kwargs):
        if writer:
            rag.write_upload_progress(writer, "reading")
            rag.write_upload_progress(writer, "summarizing")
        return {"filename": "source.txt", "chunks": 2, "summary_status": "completed", "summary_text": "Summary."}

    async def upload(self, *, accept=None, project_id="", filename="source.txt"):
        headers = [(b"accept", accept.encode())] if accept else []
        request = Request({"type": "http", "method": "POST", "path": "/api/upload", "headers": headers})
        return await api.upload_document(request, UploadFile(file=io.BytesIO(b"Source facts."), filename=filename),
                                         "chat", "false", project_id)

    @staticmethod
    async def collect(response):
        return [json.loads(part.removeprefix("data: ")) async for part in response.body_iterator
                if part.startswith("data: ")]

    async def test_progress_arrives_while_worker_is_running_and_complete_follows_publication(self):
        release = threading.Event()

        def index(**kwargs):
            result = self.index_document(**kwargs)
            if not release.wait(5):
                raise TimeoutError("test did not release worker")
            return result

        self.index.side_effect = index
        response = await self.upload()
        self.assertIsInstance(response, StreamingResponse)
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        iterator = response.body_iterator
        try:
            first = await asyncio.wait_for(anext(iterator), 2)
            self.assertIn("upload_progress", first)
            self.publish.assert_not_called()
        finally:
            release.set()
        events = [json.loads(first.removeprefix("data: ")), *await self.collect(response)]
        self.assertIn("upload_complete", events[-1])
        self.publish.assert_called_once()
        self.assertEqual(sum("upload_complete" in event for event in events), 1)
        self.assertEqual({next(iter(event.values()))["document_id"] for event in events},
                         {events[-1]["upload_complete"]["document_id"]})

    async def test_documents_always_stream_even_when_accept_requests_json(self):
        response = await self.upload(accept="application/json")
        self.assertIsInstance(response, StreamingResponse)
        self.assertEqual(response.status_code, 200)
        events = await self.collect(response)
        self.assertTrue(events[-1]["upload_complete"]["success"])
        self.assertTrue(callable(self.index.call_args.kwargs["writer"]))

    async def test_partial_retains_file_and_never_publishes(self):
        self.index.return_value = {**self.index_document(), "summary_status": "partial"}
        self.index.side_effect = None
        events = await self.collect(await self.upload())
        self.assertEqual(events[-1]["upload_partial"]["status"], "partial")
        self.publish.assert_not_called()
        self.assertEqual(len(list(Path(self.directory).iterdir())), 1)
        self.assertFalse(any("upload_complete" in event for event in events))

    async def test_project_registration_precedes_publication_and_completion(self):
        self.conversation.return_value = {"user_id": "an", "project_id": "project"}
        self.publish.side_effect = lambda *args: self.register.assert_called_once()
        events = await self.collect(await self.upload(project_id="project"))
        self.assertIn("upload_complete", events[-1])
        self.publish.assert_called_once()

    async def test_summary_failure_sends_error_and_removes_file(self):
        self.index.side_effect = RuntimeError("summary unavailable")
        events = await self.collect(await self.upload())
        self.assertEqual(events[-1]["upload_error"]["message"], "summary unavailable")
        self.assertEqual(list(Path(self.directory).iterdir()), [])
        self.publish.assert_not_called()

    async def test_publication_failure_rolls_back_project_file_vectors_and_checkpoints(self):
        self.conversation.return_value = {"project_id": "project"}
        self.publish.side_effect = RuntimeError("publication failed")
        events = await self.collect(await self.upload(project_id="project"))
        document_id = events[-1]["upload_error"]["document_id"]
        self.discard.assert_called_once_with(document_id)
        self.delete_jobs.assert_called_once_with({"document_id": document_id})
        self.delete_project_file.assert_called_once_with("project", document_id)
        self.assertEqual(list(Path(self.directory).iterdir()), [])
        self.assertFalse(any("upload_complete" in event for event in events))

    async def test_registration_failure_rolls_back_before_publication(self):
        self.conversation.return_value = {"project_id": "project"}
        self.register.side_effect = RuntimeError("registry unavailable")
        events = await self.collect(await self.upload(project_id="project"))
        self.assertIn("upload_error", events[-1])
        self.discard.assert_called_once()
        self.publish.assert_not_called()
        self.assertEqual(list(Path(self.directory).iterdir()), [])

    async def test_cleanup_failure_retains_original_file(self):
        self.publish.side_effect = RuntimeError("publication failed")
        self.discard.side_effect = RuntimeError("cleanup failed")
        with self.assertLogs(level="ERROR"):
            events = await self.collect(await self.upload())
        self.assertIn("upload_error", events[-1])
        self.assertEqual(len(list(Path(self.directory).iterdir())), 1)

    async def test_other_user_in_same_personal_chat_is_rejected_before_stream_or_disk_write(self):
        self.conversation.return_value = {"user_id": "binh"}
        response = await self.upload()
        self.assertEqual(response.status_code, 403)
        self.assertIsInstance(response, JSONResponse)
        self.index.assert_not_called()
        self.assertEqual(list(Path(self.directory).iterdir()), [])

    async def test_project_viewer_is_rejected_before_stream_or_disk_write(self):
        self.conversation.return_value = {"project_id": "project"}
        self.can_edit.return_value = False
        response = await self.upload(project_id="project")
        self.assertEqual(response.status_code, 403)
        self.index.assert_not_called()
        self.assertEqual(list(Path(self.directory).iterdir()), [])

    async def test_concurrent_uploads_have_separate_event_streams(self):
        responses = await asyncio.gather(self.upload(), self.upload())
        streams = await asyncio.gather(*(self.collect(response) for response in responses))
        identities = [{next(iter(event.values()))["document_id"] for event in events} for events in streams]
        self.assertEqual([len(ids) for ids in identities], [1, 1])
        self.assertTrue(identities[0].isdisjoint(identities[1]))

    async def test_slow_consumer_keeps_terminal_event_when_progress_queue_fills(self):
        def index(**kwargs):
            for _ in range(100):
                kwargs["writer"]({"stage": "reading", "percent": 5})
            return self.index_document()

        self.index.side_effect = index
        response = await self.upload()
        await asyncio.wait_for(asyncio.gather(*api._upload_tasks), 2)
        events = await self.collect(response)
        self.assertLessEqual(len(events), 32)
        self.assertIn("upload_complete", events[-1])

    async def test_accepted_file_is_processed_even_before_response_body_is_consumed(self):
        response = await self.upload()
        await asyncio.wait_for(asyncio.gather(*api._upload_tasks), 2)
        self.publish.assert_called_once()
        self.assertFalse(api._upload_tasks)
        await self.collect(response)

    async def test_http_multipart_upload_streams_without_accept_and_preserves_early_errors(self):
        application = FastAPI()
        application.include_router(api.router)
        with TestClient(application) as client:
            response = await asyncio.to_thread(client.post, "/upload",
                                              data={"thread_id": "chat"}, files={"file": ("source.txt", b"Facts")})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
            events = [json.loads(part[6:]) for part in response.text.strip().split("\n\n")]
            self.assertIn("upload_complete", events[-1])
            self.index.reset_mock()
            denied = await asyncio.to_thread(client.post, "/upload",
                                            data={"thread_id": "chat"}, files={"file": ("source.exe", b"Facts")})
            self.assertEqual(denied.status_code, 400)
            self.assertEqual(denied.headers["content-type"], "application/json")
            self.index.assert_not_called()

    async def test_disconnect_still_finishes_publication_and_releases_task(self):
        release = threading.Event()

        def index(**kwargs):
            result = self.index_document(**kwargs)
            if not release.wait(5):
                raise TimeoutError("test did not release worker")
            return result

        self.index.side_effect = index
        response = await self.upload()
        try:
            await asyncio.wait_for(anext(response.body_iterator), 2)
            await response.body_iterator.aclose()
        finally:
            release.set()
        await asyncio.wait_for(asyncio.gather(*api._upload_tasks), 2)
        self.publish.assert_called_once()
        self.assertFalse(api._upload_tasks)

    async def test_waiting_worker_sends_heartbeat(self):
        release = threading.Event()

        def index(**kwargs):
            result = self.index_document(**kwargs)
            if not release.wait(5):
                raise TimeoutError("test did not release worker")
            return result

        self.index.side_effect = index
        with patch.object(api.cfg, "UPLOAD_PROGRESS_HEARTBEAT_SECONDS", 0.01):
            response = await self.upload()
            try:
                for _ in range(8):
                    part = await asyncio.wait_for(anext(response.body_iterator), 2)
                    if part.startswith(": keep-alive"):
                        break
                self.assertTrue(part.startswith(": keep-alive"))
            finally:
                release.set()
            await self.collect(response)


class FrontendUploadProgressTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is needed for browser logic checks")
    def test_progress_and_stream_reader(self):
        result = subprocess.run([shutil.which("node"), "tests/upload_progress_frontend.cjs"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
