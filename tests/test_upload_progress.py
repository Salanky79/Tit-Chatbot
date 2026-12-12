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


class RagGeneratorTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "source.txt"
        self.path.write_text("Document facts. " * 200, encoding="utf-8")
        self.store = Mock()
        self.enterContext(patch.object(rag, "get_vectorstore", return_value=self.store))
        self.enterContext(patch.object(rag, "summarize_documents", return_value=SummaryResult("A summary.")))
        self.enterContext(patch.object(rag.cfg, "RAG_SCAN_BATCH_SIZE", 2))

    def test_batches_report_only_committed_writes(self):
        events = []
        for event in rag.iter_document_ingestion(str(self.path), "chat", publish=False):
            events.append(event)
            if "completed_batches" in event:
                self.assertEqual(event["completed_batches"], self.store.add_documents.call_count)
        self.assertEqual([event["stage"] for event in events[:4]],
                         ["reading", "splitting", "summarizing", "indexing"])
        percentages = [event["percent"] for event in events]
        self.assertEqual(percentages, sorted(percentages))
        self.assertEqual(percentages[-1], 94)

    def test_failed_batch_is_not_counted_and_is_rolled_back(self):
        events = []
        self.store.add_documents.side_effect = RuntimeError("write failed")
        with patch.object(rag, "discard_document_records") as discard:
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                for event in rag.iter_document_ingestion(str(self.path), "chat", document_id="one"):
                    events.append(event)
        discard.assert_called_once_with("one")
        self.assertFalse(any("completed_batches" in event for event in events))

    def test_closing_after_a_written_batch_rolls_back_and_stops_next_batch(self):
        events = rag.iter_document_ingestion(str(self.path), "chat", document_id="one", publish=False)
        with patch.object(rag, "discard_document_records") as discard:
            for event in events:
                if "completed_batches" in event:
                    break
            events.close()
        self.assertEqual(self.store.add_documents.call_count, 1)
        discard.assert_called_once_with("one")

    def test_non_streaming_wrapper_still_returns_dictionary(self):
        result = rag.add_document_to_rag(str(self.path), "chat", publish=False)
        self.assertEqual(result["summary_status"], "completed")
        self.assertGreater(result["chunks"], 0)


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
        self.index = self.enterContext(patch.object(api, "iter_document_ingestion", side_effect=self.index_document))

    @staticmethod
    def index_document(**kwargs):
        yield rag.document_progress("reading")
        yield rag.document_progress("summarizing")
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

    async def test_progress_is_lazy_and_complete_follows_publication(self):
        response = await self.upload()
        self.assertIsInstance(response, StreamingResponse)
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        first = await anext(response.body_iterator)
        self.assertIn("reading", first)
        self.publish.assert_not_called()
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
        self.assertNotIn("writer", self.index.call_args.kwargs)

    async def test_partial_retains_file_and_never_publishes(self):
        def partial(**kwargs):
            yield rag.document_progress("reading")
            return {"filename": "source.txt", "chunks": 2, "summary_status": "partial", "summary_text": "Draft."}
        self.index.side_effect = partial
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

    async def test_closing_before_next_stage_does_not_continue_ingestion(self):
        advanced = Mock()
        def index(**kwargs):
            yield rag.document_progress("reading")
            advanced()
            yield rag.document_progress("summarizing")
        self.index.side_effect = index
        response = await self.upload()
        response.upload_events.close()
        advanced.assert_not_called()
        self.publish.assert_not_called()
        self.assertEqual(list(Path(self.directory).iterdir()), [])

    async def test_closing_after_indexing_rolls_back_pending_document(self):
        response = await self.upload()
        while True:
            frame = await anext(response.body_iterator)
            if "finalizing" in frame:
                break
        response.upload_events.close()
        self.discard.assert_called_once()
        self.delete_jobs.assert_called_once()
        self.publish.assert_not_called()
        self.assertEqual(list(Path(self.directory).iterdir()), [])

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

    async def test_send_failure_closes_upload_and_removes_file(self):
        response = await self.upload()
        async def receive():
            return {"type": "http.disconnect"}
        async def send(message):
            if message["type"] == "http.response.body":
                raise OSError("client disconnected")
        from starlette.requests import ClientDisconnect
        with self.assertRaises(ClientDisconnect):
            await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
        self.publish.assert_not_called()
        self.assertEqual(list(Path(self.directory).iterdir()), [])

    async def test_disconnect_during_step_waits_then_rolls_back_without_next_stage(self):
        entered = threading.Event()
        release = threading.Event()
        next_stage = Mock()
        def index(**kwargs):
            yield rag.document_progress("reading")
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test did not release step")
            yield rag.document_progress("summarizing")
            next_stage()
            return {}
        self.index.side_effect = index
        response = await self.upload()
        async def receive():
            await asyncio.to_thread(entered.wait, 2)
            release.set()
            return {"type": "http.disconnect"}
        async def send(message):
            pass
        await response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send)
        next_stage.assert_not_called()
        self.publish.assert_not_called()
        self.assertEqual(list(Path(self.directory).iterdir()), [])


class FrontendUploadProgressTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is needed for browser logic checks")
    def test_progress_and_stream_reader(self):
        result = subprocess.run([shutil.which("node"), "tests/upload_progress_frontend.cjs"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
