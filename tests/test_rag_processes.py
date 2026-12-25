"""Real HTTP, MongoDB and persistent Chroma. Set SUMMARY_TEST_MONGOD to run."""

import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx
from bson import decode_file_iter
from pymongo import MongoClient


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def until(check, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.15)
    raise AssertionError("Timed out waiting for " + check.__name__)


def run_service(role, root, db_port, port):
    # Both children use the isolated server, never the application database.
    import config as cfg
    import storage.mongo_client as storage
    import uvicorn

    root = Path(root)
    storage._client = MongoClient("127.0.0.1", int(db_port))
    cfg.UPLOAD_DIR = str(root / "uploads")
    cfg.CHROMA_DIR = str(root / "chroma")
    if role == "api":
        from app import app
        assert "services.documents.rag" not in sys.modules
    else:
        from rag_service import app
        from services.documents import rag
        from services.documents.summarization import SummaryResult
        from tests.rag_support import FixedEmbeddings

        def summary(chunks, **kwargs):
            (root / "summarizing").touch()
            until(lambda: (root / "release").exists())
            return SummaryResult("A complete local summary.")

        rag.summarize_documents = summary
        rag.get_embeddings = FixedEmbeddings
    uvicorn.run(app, host="127.0.0.1", port=int(port), log_level="warning")


@unittest.skipUnless(os.environ.get("SUMMARY_TEST_MONGOD"), "set SUMMARY_TEST_MONGOD for two-process test")
class ProcessRestartTests(unittest.TestCase):
    def test_api_restart_during_accepted_upload(self):
        from scripts.migrate_rag_jobs import migrate
        from services.documents import upload_jobs
        import config as cfg

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        mongo_port, rag_port, api_port = free_port(), free_port(), free_port()
        env = dict(os.environ, RAG_SERVICE_PORT=str(rag_port), RAG_SERVICE_TOKEN="local-test-only",
                   MONGODB_DB_NAME="rag_restart_test", LANGSMITH_TRACING="false")
        log = self.enterContext((root / "services.log").open("wb"))

        def launch(arguments):
            proc = subprocess.Popen(arguments, env=env, stdout=log, stderr=log,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            def stop():
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=20)
            self.addCleanup(stop)
            return proc

        data = root / "db"
        data.mkdir()
        launch([os.environ["SUMMARY_TEST_MONGOD"], "--dbpath", str(data), "--port", str(mongo_port),
                "--bind_ip", "127.0.0.1", "--logpath", str(root / "mongo.log")])
        mongo = self.enterContext(MongoClient("127.0.0.1", mongo_port, serverSelectionTimeoutMS=20000))
        mongo.admin.command("ping")
        db = mongo.rag_restart_test
        # Migrate real legacy indexes and check old IDs/results before launching either child.
        old = db.upload_jobs
        old.create_index("document_id", unique=True)
        old.insert_one({"document_id": "cached", "status": "completed", "result": {"status": "completed"}})
        old.insert_one({"document_id": "missing", "status": "queued", "filename": "lost.txt",
                        "file_path": str(root / "uploads" / "missing"), "content_sha256": "missing"})
        original = list(old.find().sort("_id", 1))
        backup = root / "backup.bson"
        with patch.object(cfg, "UPLOAD_DIR", str(root / "uploads")):
            self.assertEqual(migrate(db)["state"], "preview")
            backup.write_bytes(b"previous backup")
            with self.assertRaises(FileExistsError):
                migrate(db, backup=backup)
            self.assertEqual(list(old.find().sort("_id", 1)), original)
            backup = root / "new-backup.bson"
            self.assertEqual(migrate(db, backup=backup)["state"], "migrated")
            self.assertEqual(migrate(db)["state"], "already migrated")
        with backup.open("rb") as stream:
            self.assertEqual(list(decode_file_iter(stream)), original)
        self.assertEqual(db[upload_jobs.COLLECTION].find_one({"document_id": "missing"})["status"], "error")
        self.assertEqual(db[upload_jobs.COLLECTION].count_documents({}), 2)

        def serve(role, port):
            proc = launch([sys.executable, "-m", "tests.test_rag_processes", role, str(root),
                           str(mongo_port), str(port)])
            def ready():
                if proc.poll() is not None:
                    self.fail((root / "services.log").read_text(errors="replace")[-3000:])
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.2):
                        return True
                except OSError:
                    return False
            until(ready)
            return proc

        rag = serve("rag", rag_port)
        api = serve("api", api_port)
        http = self.enterContext(httpx.Client(trust_env=False, timeout=60))
        endpoint = f"http://127.0.0.1:{api_port}/api/upload"
        fields = {"thread_id": "restart-chat"}
        files = {"file": ("report.txt", b"Specific local evidence.")}
        jobs = db[upload_jobs.COLLECTION]
        with ThreadPoolExecutor(3) as pool:
            pending = pool.submit(http.post, endpoint, data=fields, files=files)
            until(lambda: (root / "summarizing").exists(), 45)
            waiting = [pool.submit(http.post, endpoint, data={"thread_id": name}, files=files)
                       for name in ("second-chat", "third-chat")]
            until(lambda: jobs.count_documents({"status": "queued"}) == 2)
            self.assertEqual(jobs.count_documents({"status": "running"}), 1)
            api.terminate()
            api.wait(timeout=15)
            for request in [pending, *waiting]:
                with self.assertRaises(httpx.TransportError):
                    request.result(timeout=10)
        rpc = f"http://127.0.0.1:{rag_port}/operations/search_rag"
        search = {"query": "evidence", "thread_id": "restart-chat"}
        self.assertEqual(http.post(rpc, json=search).status_code, 403)
        headers = {"X-Rag-Token": env["RAG_SERVICE_TOKEN"]}
        self.assertEqual(http.post(rpc, json=search, headers=headers).json()[0], [])
        (root / "release").touch()
        completed = until(lambda: jobs.find_one({**fields, "status": "completed"}))
        until(lambda: jobs.count_documents({"status": "completed", "thread_id": {"$exists": True}}) == 3)
        self.assertIsNone(rag.poll())
        self.assertTrue(http.post(rpc, json=search, headers=headers).json()[0])
        second_api = serve("api", api_port)
        self.assertNotEqual(api.pid, second_api.pid)
        self.assertEqual(http.post(endpoint, data=fields, files=files).json(), completed["result"])
        self.assertEqual(jobs.count_documents(fields), 1)


if __name__ == "__main__":
    run_service(*sys.argv[1:])
