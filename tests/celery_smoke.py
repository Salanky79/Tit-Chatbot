"""Opt-in Linux smoke test with real Redis, MongoDB, Chroma and separate processes.

Run with python -m tests.celery_smoke inside the application container.
The runner requires an isolated MONGODB_DB_NAME prefixed with tit_celery_smoke_.
"""

import concurrent.futures
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from datetime import timedelta
from pathlib import Path

import httpx
from bson import ObjectId
from langchain_core.embeddings import Embeddings

import config as cfg
from storage.mongo_client import get_db


class SmokeEmbeddings(Embeddings):
    def embed_documents(self, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]

    def embed_query(self, text):
        return [1.0, 0.0, 0.0]


def until(check, seconds=40):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for the isolated smoke test.")


def install_test_models():
    from services.documents import rag, summarization
    original_summary = rag.summarize_documents
    rag.get_embeddings = SmokeEmbeddings
    cfg.RAG_SCAN_BATCH_SIZE = 1

    def invoke(*args, **kwargs):
        get_db().smoke_invocations.insert_one({"pid": os.getpid()})
        return "Synthetic summary used to verify queue delivery and checkpoint reuse."

    def summarize(documents, **kwargs):
        document_id = documents[0].metadata["document_id"]
        get_db().smoke_events.insert_one({"document_id": document_id, "event": "summarizing"})
        until(lambda: not get_db().smoke_controls.find_one({"document_id": document_id, "hold_summary": True}))
        return original_summary(documents, **kwargs)

    original_store = rag.get_vectorstore

    def store():
        vectorstore = original_store()
        if not getattr(vectorstore, "_smoke_wrapped", False):
            add = vectorstore._collection.upsert
            def write(**kwargs):
                result = add(**kwargs)
                document_id = kwargs["metadatas"][0]["document_id"]
                get_db().smoke_events.insert_one({"document_id": document_id, "event": "indexed"})
                until(lambda: not get_db().smoke_controls.find_one({"document_id": document_id, "hold_index": True}))
                return result
            vectorstore._collection.upsert = write
            vectorstore._smoke_wrapped = True
        return vectorstore

    rag.summarize_documents = summarize
    rag.get_vectorstore = store
    summarization._invoke = invoke
    summarization._build_summary_model = lambda *args, **kwargs: object()


def run_process(mode):
    install_test_models()
    if mode == "worker":
        from services.documents.celery_app import celery_app
        celery_app.worker_main(["worker", "--loglevel=WARNING", "--pool=prefork", "--concurrency=1",
                                "--queues=uploads,maintenance", "--without-gossip", "--without-mingle"])
    else:
        import uvicorn
        from app import app
        from api import documents
        documents.get_current_user = lambda request: {"id": request.headers["x-smoke-user"]}
        uvicorn.run(app, host="127.0.0.1", port=8099, log_level="warning")


class CeleryProcessSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not get_db().name.startswith("tit_celery_smoke_"):
            raise RuntimeError("Set an isolated MONGODB_DB_NAME starting with tit_celery_smoke_.")
        install_test_models()
        cls.processes = []
        cls.logs = []
        cls.addClassCleanup(cls.cleanup_processes)
        cls.api = cls.start("api")
        cls.worker = cls.start("worker")
        def ready():
            try:
                return httpx.get("http://127.0.0.1:8099/", timeout=2).status_code == 200
            except httpx.HTTPError:
                return False
        until(ready)
        from services.documents.celery_app import celery_app
        until(lambda: celery_app.control.ping(timeout=0.5))

    @classmethod
    def start(cls, mode):
        log = open(Path(cfg.UPLOAD_DIR).parent / f"{mode}.log", "a")
        cls.logs.append(log)
        process = subprocess.Popen([sys.executable, "-m", "tests.celery_smoke", mode],
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        cls.processes.append(process)
        return process

    @classmethod
    def stop(cls, process):
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)

    @classmethod
    def cleanup_processes(cls):
        for process in cls.processes:
            cls.stop(process)
        for log in cls.logs:
            log.close()
        try:
            from services.documents import rag
            rag.get_vectorstore()._client.delete_collection(cfg.CHROMA_COLLECTION)
        finally:
            from storage.mongo_client import close_client
            get_db().client.drop_database(get_db().name)
            close_client()

    def setUp(self):
        self.user = str(ObjectId())
        self.thread = "smoke-" + str(ObjectId())

    def upload(self, user=None, thread=None, content=b"Synthetic local upload source."):
        return httpx.post("http://127.0.0.1:8099/api/upload", timeout=15,
                          headers={"x-smoke-user": user or self.user},
                          data={"thread_id": thread or self.thread},
                          files={"file": ("smoke.txt", content, "text/plain")})

    def completed(self, document_id):
        return until(lambda: get_db().job_reloading.find_one({"document_id": document_id, "status": "completed"}))

    def test_1_completed_duplicate_and_query_use_the_same_document(self):
        first = self.upload()
        self.assertIn(first.status_code, (200, 202))
        document_id = first.json()["document_id"]
        self.completed(document_id)
        invocations = get_db().smoke_invocations.count_documents({})
        second = self.upload()
        self.assertEqual(second.json()["document_id"], document_id)
        self.assertEqual(second.json()["status"], "completed")
        self.assertEqual(get_db().smoke_invocations.count_documents({}), invocations)
        from services.documents import rag
        chunks, _ = rag.search_rag("source", self.thread, self.user)
        self.assertTrue(chunks)

    def test_2_api_restart_preserves_an_inflight_worker(self):
        from services.documents import upload_jobs
        from storage.conversations import create_or_update_conversation
        create_or_update_conversation(self.thread, "smoke", user_id=self.user)
        job = upload_jobs.submit_upload({"thread_id": self.thread, "user_id": self.user},
                                        "smoke.txt", b"Synthetic local upload source.")
        get_db().smoke_controls.insert_one({"document_id": job["document_id"], "hold_summary": True})
        response = self.upload()
        self.assertEqual(response.status_code, 202)
        until(lambda: get_db().smoke_events.find_one({"document_id": job["document_id"], "event": "summarizing"}))
        worker_pid = self.worker.pid
        self.stop(self.api)
        get_db().smoke_controls.delete_many({"document_id": job["document_id"]})
        self.completed(job["document_id"])
        self.assertIsNone(self.worker.poll())
        self.assertEqual(worker_pid, self.worker.pid)
        type(self).api = self.start("api")
        def ready():
            try:
                return httpx.get("http://127.0.0.1:8099/", timeout=2).status_code == 200
            except httpx.HTTPError:
                return False
        until(ready)
        self.assertEqual(self.upload().json()["status"], "completed")

    def test_3_three_users_have_independent_jobs(self):
        users = [str(ObjectId()) for _ in range(3)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            futures = [executor.submit(self.upload, user, self.thread + user) for user in users]
            ids = [future.result().json()["document_id"] for future in futures]
        self.assertEqual(len(set(ids)), 3)
        jobs = [self.completed(document_id) for document_id in ids]
        self.assertEqual({job["user_id"] for job in jobs}, set(users))

    def test_4_worker_crash_reuses_summary_and_deduplicates_partial_index(self):
        from services.documents import rag, upload_dispatcher, upload_jobs
        from storage.conversations import create_or_update_conversation
        create_or_update_conversation(self.thread, "smoke", user_id=self.user)
        job = upload_jobs.submit_upload({"thread_id": self.thread, "user_id": self.user},
                                        "smoke.txt", b"Synthetic local upload source.")
        get_db().smoke_controls.insert_one({"document_id": job["document_id"], "hold_index": True})
        upload_dispatcher.send_upload(job)
        until(lambda: get_db().smoke_events.find_one({"document_id": job["document_id"], "event": "indexed"}))
        invocations = get_db().smoke_invocations.count_documents({})
        self.stop(self.worker)
        get_db().smoke_controls.delete_many({"document_id": job["document_id"]})
        get_db().job_reloading.update_one({"_id": job["_id"]}, {
            "$set": {"lease_until": upload_jobs.now() - timedelta(seconds=1)}})
        upload_dispatcher.recover_uploads()
        type(self).worker = self.start("worker")
        current = self.completed(job["document_id"])
        self.assertNotEqual(current["celery_task_id"], job["celery_task_id"])
        self.assertEqual(get_db().smoke_invocations.count_documents({}), invocations)
        records = rag.get_vectorstore()._collection.get(where={"document_id": job["document_id"]}, include=[])
        self.assertEqual(len(records["ids"]), 2)

    def hold_upload(self):
        from services.documents import upload_jobs
        from storage.conversations import create_or_update_conversation
        create_or_update_conversation(self.thread, "smoke", user_id=self.user)
        job = upload_jobs.submit_upload({"thread_id": self.thread, "user_id": self.user},
                                        "smoke.txt", b"Synthetic local upload source.")
        get_db().smoke_controls.insert_one({"document_id": job["document_id"], "hold_summary": True})
        return job

    def open_progress(self):
        return httpx.stream("POST", "http://127.0.0.1:8099/api/upload", timeout=20,
                            headers={"x-smoke-user": self.user, "Accept": "text/event-stream"},
                            data={"thread_id": self.thread},
                            files={"file": ("smoke.txt", b"Synthetic local upload source.")})

    def test_5_sse_arrives_before_the_worker_finishes(self):
        from services.documents import upload_jobs
        job = self.hold_upload()
        stages = []
        result = None
        try:
            with self.open_progress() as response:
                self.assertIn("text/event-stream", response.headers["content-type"])
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line[5:])
                    if "stage" in event:
                        stages.append(event["stage"])
                    if event.get("stage") == "summarizing":
                        self.assertEqual(upload_jobs.get_upload(job["document_id"])["status"], "running")
                        # JSON waits for 1s in this fixture. SSE stays open.
                        time.sleep(1.5)
                        get_db().smoke_controls.delete_many({"document_id": job["document_id"]})
                    if "result" in event:
                        result = event["result"]
        finally:
            get_db().smoke_controls.delete_many({"document_id": job["document_id"]})
        self.assertEqual(stages, ["queued", "extracting", "chunking", "summarizing", "indexing", "publishing"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["percent"], 100)

    def test_6_disconnect_does_not_cancel_the_worker(self):
        job = self.hold_upload()
        saw_summary = False
        try:
            with self.open_progress() as response:
                for line in response.iter_lines():
                    if line.startswith("data:") and json.loads(line[5:]).get("stage") == "summarizing":
                        saw_summary = True
                        break
        finally:
            get_db().smoke_controls.delete_many({"document_id": job["document_id"]})
        self.assertTrue(saw_summary)
        self.completed(job["document_id"])
        self.assertEqual(self.upload().json()["document_id"], job["document_id"])


if __name__ == "__main__":
    Path(cfg.UPLOAD_DIR).mkdir(parents=True, exist_ok=True)
    if len(sys.argv) > 1 and sys.argv[1] in ("api", "worker"):
        run_process(sys.argv[1])
    else:
        unittest.main(verbosity=2)
