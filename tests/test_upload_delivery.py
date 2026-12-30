"""Broker gaps, duplicate delivery, recovery and Mongo schema migration."""

import tempfile
import asyncio
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from kombu.exceptions import OperationalError

from scripts.migrate_rag_jobs import migrate
from services.documents import upload_dispatcher, upload_jobs, upload_tasks
from tests.rag_support import mock_upload_jobs


class UploadDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.db = mock_upload_jobs(self)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.enterContext(patch.object(upload_jobs.cfg, "UPLOAD_DIR", self.directory.name))
        self.context = {"user_id": "an", "thread_id": "chat", "project_id": ""}

    def job(self):
        return upload_jobs.submit_upload(self.context, "file.txt", b"Original source.")

    def test_broker_outage_leaves_durable_work_for_recovery(self):
        job = self.job()
        with patch.object(upload_dispatcher.celery_app, "send_task", side_effect=OperationalError("offline")):
            with self.assertRaises(upload_dispatcher.QueueUnavailable):
                upload_dispatcher.send_upload(job)
        current = upload_jobs.get_upload(job["document_id"])
        self.assertEqual(current["status"], "queued")
        self.assertIsNone(current["dispatched_at"])
        self.assertTrue(Path(current["file_path"]).is_file())
        with patch.object(upload_dispatcher.celery_app, "send_task") as send:
            upload_dispatcher.recover_uploads()
        self.assertEqual(send.call_args.kwargs["task_id"], job["celery_task_id"])

    def test_duplicate_requests_reserve_one_broker_dispatch(self):
        job = self.job()
        with patch.object(upload_dispatcher.celery_app, "send_task") as send:
            upload_dispatcher.send_upload(job)
            upload_dispatcher.send_upload(job)
        send.assert_called_once()

    def test_full_waiter_pool_returns_without_queueing_more_waits(self):
        with patch.object(upload_dispatcher, "_wait_slots", threading.BoundedSemaphore(0)), \
                patch.object(upload_dispatcher, "_waiters") as executor:
            with self.assertRaises(upload_dispatcher.QueueUnavailable):
                asyncio.run(upload_dispatcher.wait_upload(self.job()))
        executor.submit.assert_not_called()

    def test_recovery_fences_the_dead_attempt_and_keeps_document_identity(self):
        job = self.job()
        owner = upload_jobs.claim_upload(job["document_id"], task_id=job["celery_task_id"])
        self.db.job_reloading.update_one({"_id": job["_id"]}, {"$set": {
            "lease_until": upload_jobs.now() - timedelta(seconds=1)}})
        with patch.object(upload_dispatcher.celery_app, "send_task") as send:
            upload_dispatcher.recover_uploads()
        current = upload_jobs.get_upload(job["document_id"])
        self.assertEqual(current["status"], "queued")
        self.assertNotEqual(current["celery_task_id"], job["celery_task_id"])
        self.assertEqual(send.call_args.kwargs["args"], [job["document_id"]])
        self.assertIsNone(upload_jobs.claim_upload(job["document_id"], task_id=job["celery_task_id"]))
        with self.assertRaises(upload_jobs.UploadOwnershipLost):
            upload_jobs.finish_upload(owner, {"success": True, "status": "completed"})

    def test_duplicate_delivery_cannot_finish_a_live_owner(self):
        job = self.job()
        owner = upload_jobs.claim_upload(job["document_id"], task_id=job["celery_task_id"])
        result = upload_tasks.ingest_upload.apply(args=[job["document_id"]],
                                                  task_id=job["celery_task_id"], throw=True)
        self.assertEqual(result.state, "IGNORED")
        self.assertEqual(upload_jobs.get_upload(job["document_id"])["worker_token"], owner["worker_token"])

    def test_recovery_does_not_restart_quota_pauses_or_permanent_errors(self):
        job = self.job()
        for status in ("partial", "error", "interrupted", "completed"):
            self.db.job_reloading.update_one({"_id": job["_id"]}, {"$set": {"status": status}})
            with patch.object(upload_dispatcher.celery_app, "send_task") as send:
                upload_dispatcher.recover_uploads()
            send.assert_not_called()

    def test_migration_preserves_ids_results_and_upgrades_an_existing_target(self):
        job = self.job()
        result = {"success": True, "status": "completed", "document_id": job["document_id"]}
        self.db.job_reloading.update_one({"_id": job["_id"]}, {
            "$set": {"status": "completed", "result": result},
            "$unset": {"celery_task_id": "", "dispatched_at": ""},
        })
        self.db.create_collection("upload_jobs")
        preview = migrate(self.db)
        self.assertEqual(preview["updated_jobs"], 1)
        backup = Path(self.directory.name) / "jobs.bson"
        migrate(self.db, backup=backup)
        current = upload_jobs.get_upload(job["document_id"])
        self.assertEqual(current["_id"], job["_id"])
        self.assertEqual(current["result"], result)
        self.assertTrue(current["celery_task_id"])
        self.assertEqual(migrate(self.db)["updated_jobs"], 0)
        self.assertTrue(backup.is_file())

    def test_two_populated_collections_stop_migration_before_writing(self):
        self.job()
        self.db.upload_jobs.insert_one({"legacy": True})
        with self.assertRaises(ValueError):
            migrate(self.db)
        self.assertEqual(self.db.upload_jobs.count_documents({}), 1)
