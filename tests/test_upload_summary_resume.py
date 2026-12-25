"""Upload and the existing summary tool share one checkpoint/cache pipeline."""

import asyncio
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

import mongomock
from bson import ObjectId
from starlette.datastructures import UploadFile

from agent_tools import documents as document_tools
from api import documents as api
from services.documents import upload_worker
from services.documents import rag, summarization, summary_jobs
from services.documents.summarization import SummaryResult
from storage import conversations
from tests.rag_support import MemoryRagStore, collect_upload, mock_upload_jobs


class UploadSummaryResumeTests(unittest.TestCase):
    def setUp(self):
        client = mongomock.MongoClient()
        self.addCleanup(client.close)
        self.db = client.upload_resume
        mock_upload_jobs(self, self.db)
        self.store = MemoryRagStore()
        self.an, self.binh, self.project = [str(ObjectId()) for _ in range(3)]
        self.thread = "upload-chat"
        self.project_id = ""
        self.fail_at = ("map", 5)
        self.calls = []
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        settings = summarization.SummarySettings(input_tokens=1100, workers=1, stagger_seconds=0,
            framing_tokens=32)

        def invoke(llm, prompt, stage, number, **kwargs):
            self.calls.append((stage, number))
            if (stage, number) == self.fail_at:
                raise RuntimeError("daily token quota reached")
            return f"Completed {stage} section {number}."

        self.invoke = Mock(side_effect=invoke)
        for patcher in (
            patch.object(summary_jobs, "get_collection", side_effect=self.db.get_collection),
            patch.object(conversations, "get_collection", side_effect=self.db.get_collection),
            patch.object(rag, "get_vectorstore", return_value=self.store),
            patch.object(api.cfg, "UPLOAD_DIR", self.tmp.name),
            patch.object(api, "get_current_user", return_value={"id": self.an}),
            patch.object(summarization.SummarySettings, "from_env", return_value=settings),
            patch.object(summarization, "_build_groq_llm", return_value=object()),
            patch.object(summarization, "_invoke", self.invoke),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        summary_jobs.ensure_summary_indexes.cache_clear()
        self.addCleanup(summary_jobs.ensure_summary_indexes.cache_clear)

    def upload(self, text="Physics source with facts and equations. " * 500):
        response, result, _ = asyncio.run(collect_upload(api.upload_document(
            Mock(), UploadFile(filename="physics.txt", file=io.BytesIO(text.encode())),
            self.thread, "false", self.project_id,
        )))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(result["success"], result)
        return response, result

    def resume(self, user_id=None, thread_id=None, project_id=None):
        with patch.object(document_tools, "get_current_user_id", return_value=user_id or self.an), \
                patch.object(document_tools, "get_current_thread_id", return_value=thread_id or self.thread), \
                patch.object(document_tools, "get_current_project_id", return_value=project_id or ""), \
                patch.object(document_tools, "get_current_model_name", return_value="test-model"), \
                patch.object(document_tools, "get_attachment_document_id", return_value=""), \
                patch.object(document_tools, "get_current_attachment_source", return_value=""):
            return document_tools._summarize_upload("physics.txt", "auto")

    def test_upload_retains_four_checkpoints_then_tool_resumes_only_missing_work(self):
        response, upload = self.upload()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(upload["success"])
        self.assertEqual(upload["status"], "partial")
        self.assertEqual(len(list(Path(self.tmp.name).iterdir())), 1)
        job = self.db.summary_jobs.find_one({"document_id": upload["document_id"]})
        self.assertIsNone(job["final_summary"])
        checkpoints = list(self.db.summary_job_checkpoints.find({"job_id": job["_id"], "stage": {"$regex": "^map@"}}))
        self.assertEqual({row["group_index"] for row in checkpoints}, {0, 1, 2, 3})
        self.assertEqual(rag.search_rag("physics", self.thread, self.an), ([], False))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            rag.publish_document(upload["document_id"])
        record_count = self.store._collection.count()

        self.fail_at = None
        self.calls.clear()
        result = self.resume()
        self.assertEqual(result.status, "completed", result.text)
        self.assertIn(("final", 1), self.calls)
        self.assertTrue(all(number >= 5 for stage, number in self.calls if stage == "map"))
        self.assertEqual(self.db.summary_jobs.count_documents({}), 1)
        self.assertEqual(self.store._collection.count(), record_count)
        self.assertTrue(rag.search_rag("physics", self.thread, self.an)[0])
        self.assertEqual(self.db.job_reloading.find_one()["status"], "completed")

        self.calls.clear()
        self.assertEqual(self.resume().status, "completed")
        self.assertEqual(self.calls, [])
        _, cached = self.upload()
        self.assertEqual(cached["document_id"], upload["document_id"])
        self.assertEqual(self.calls, [])

    def test_successful_upload_is_already_cached_for_the_existing_tool(self):
        self.fail_at = None
        self.upload()
        self.calls.clear()
        self.assertEqual(self.resume().status, "completed")
        self.assertEqual(self.calls, [])

    def test_final_quota_resume_does_not_repeat_any_map_group(self):
        self.fail_at = ("final", 1)
        response, _ = self.upload()
        self.assertEqual(response.status_code, 200)
        self.fail_at = None
        self.calls.clear()
        self.assertEqual(self.resume().status, "completed")
        self.assertEqual(self.calls, [("final", 1)])

    def test_single_quota_keeps_file_even_when_no_group_has_finished(self):
        settings = summarization.SummarySettings(stagger_seconds=0)
        self.fail_at = ("single", 1)
        with patch.object(summarization.SummarySettings, "from_env", return_value=settings):
            response, _ = self.upload("Short source.")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.db.summary_job_checkpoints.count_documents({}), 0)
            self.fail_at = None
            self.calls.clear()
            self.assertEqual(self.resume().status, "completed")
        self.assertEqual(self.calls, [("single", 1)])

    def test_upload_accepts_length_text_and_publishes_without_continuation(self):
        from types import SimpleNamespace
        from services.documents import summary_model
        model = SimpleNamespace(invoke=Mock(return_value=SimpleNamespace(
            content="unfinished result", response_metadata={"finish_reason": "length"})))
        with patch.object(summarization, "_invoke", wraps=summary_model._invoke), \
                patch.object(summarization, "_build_groq_llm", return_value=model):
            _, result = self.upload("Short source.")
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("percent", result)
        self.assertEqual(self.db.summary_jobs.find_one()["final_summary"], "unfinished result")
        self.assertEqual(self.db.summary_job_checkpoints.count_documents({}), 0)
        self.assertEqual(len(list(Path(self.tmp.name).iterdir())), 1)
        model.invoke.assert_called_once()
        stored = self.store._collection.get(where={"record_type": "summary"}, include=["documents", "metadatas"])
        self.assertEqual(stored["documents"], ["unfinished result"])
        self.assertTrue(stored["metadatas"][0]["ready"])

    def test_other_user_in_same_chat_cannot_resume_personal_upload(self):
        self.upload()
        self.calls.clear()
        result = self.resume(user_id=self.binh)
        self.assertEqual(result.status, "clarification")
        self.assertEqual(self.calls, [])
        self.assertFalse(self.db.summary_jobs.find_one()["final_summary"])

    def test_account_fallback_resumes_the_source_chat_job(self):
        self.upload()
        self.fail_at = None
        self.calls.clear()
        self.assertEqual(self.resume(thread_id="another-chat").status, "completed")
        self.assertEqual(self.db.summary_jobs.count_documents({}), 1)
        self.assertTrue(all(number >= 5 for stage, number in self.calls if stage == "map"))

    def test_shared_project_reader_reuses_uploader_checkpoint_without_private_data(self):
        self.project_id = self.project
        with patch.object(api, "get_project", return_value={"id": self.project}), \
                patch.object(api, "get_membership", return_value={"role": "editor"}), \
                patch.object(api, "can_edit_project", return_value=True), \
                patch.object(upload_worker, "register_project_file") as register:
            response, _ = self.upload()
        self.assertEqual(response.status_code, 200)
        register.assert_called_once()
        self.fail_at = None
        self.calls.clear()
        result = self.resume(user_id=self.binh, project_id=self.project)
        self.assertEqual(result.status, "completed", result.text)
        self.assertEqual(self.db.summary_jobs.count_documents({}), 1)
        self.assertTrue(all(number >= 5 for stage, number in self.calls if stage == "map"))
        self.assertEqual(rag.list_text_uploads(self.thread, self.binh), {})

    def test_publication_failure_after_resume_keeps_cached_summary_for_retry(self):
        self.upload()
        self.fail_at = None
        with patch.object(rag, "publish_document", side_effect=RuntimeError("write unavailable")), \
                self.assertLogs(document_tools.logger, level="ERROR"):
            self.assertEqual(self.resume().status, "error")
        self.assertTrue(self.db.summary_jobs.find_one()["final_summary"])
        self.calls.clear()
        self.assertEqual(self.resume().status, "completed")
        self.assertEqual(self.calls, [])

    def test_large_partial_draft_is_not_sent_to_the_embedding_model(self):
        with patch.object(rag, "summarize_documents", return_value=SummaryResult("x" * 50000, "partial")):
            response, upload = self.upload("Short source.")
            self.assertEqual(response.status_code, 200)
        row = self.store._collection.get(where={"record_type": "summary"}, include=["documents", "metadatas"])
        self.assertEqual(row["documents"], [""])
        self.assertFalse(row["metadatas"][0]["ready"])
        self.assertIn("x" * 50000, upload["message"])
        self.assertEqual(len(list(Path(self.tmp.name).iterdir())), 1)
