"""Queue consumption and publication in the independently supervised RAG process."""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import config as cfg
from services.documents import rag, upload_jobs
from services.localization.i18n import gettext
from storage.projects import register_project_file

logger = logging.getLogger(__name__)


class UploadWorker:
    def __init__(self, concurrency: int = 1):
        self.concurrency = concurrency
        self.wakeup = asyncio.Event()
        self.changed = asyncio.Condition()
        self.stopping = False
        self.tasks = []
        self.executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="rag-upload")

    async def start(self):
        await asyncio.to_thread(upload_jobs.ensure_upload_indexes)
        self.tasks = [asyncio.create_task(self.consume()) for _ in range(self.concurrency)]

    async def stop(self):
        self.stopping = True
        self.wakeup.set()
        await asyncio.gather(*self.tasks)
        self.executor.shutdown(wait=True)

    async def consume(self):
        while not self.stopping:
            self.wakeup.clear()
            try:
                job = await asyncio.to_thread(upload_jobs.claim_upload)
                if job:
                    await self.process(job)
                    continue
            except Exception:
                logger.exception("Could not process upload queue")
            try:
                # Also covers API exit between committing a job and contacting us.
                await asyncio.wait_for(self.wakeup.wait(), timeout=3)
            except asyncio.TimeoutError:
                pass

    async def process(self, job):
        heartbeat = asyncio.create_task(self.renew(job))
        try:
            await asyncio.get_running_loop().run_in_executor(self.executor, self.ingest, job)
        except upload_jobs.UploadOwnershipLost:
            return
        except Exception as exc:
            logger.exception("Upload %s failed", job["document_id"])
            result = self.failure(job["document_id"], str(exc))
            await asyncio.to_thread(upload_jobs.finish_upload, job, result)
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            async with self.changed:
                self.changed.notify_all()

    async def renew(self, job):
        while True:
            await asyncio.sleep(upload_jobs.LEASE_SECONDS / 3)
            await asyncio.to_thread(upload_jobs.renew_upload, job)

    @staticmethod
    def failure(document_id, message):
        return {"success": False, "status": "error", "document_id": document_id, "message": message}

    async def result(self, document_id):
        self.wakeup.set()
        async with self.changed:
            while True:
                job = await asyncio.to_thread(upload_jobs.get_upload, document_id)
                if not job:
                    return self.failure(document_id, gettext("Upload no longer available."))
                if job.get("result"):
                    return job["result"]
                if job["status"] not in {"queued", "running"}:
                    return self.failure(document_id, job.get("error") or gettext("Upload interrupted."))
                if job["status"] == "running" and upload_jobs.lease_expired(job):
                    return self.failure(document_id, gettext("Upload interrupted. Send the file again."))
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=15)
                except asyncio.TimeoutError:
                    pass  # Recheck expiry or revocation by another process.

    @staticmethod
    def ingest(job):
        document_id = job["document_id"]
        path = (cfg.PROJECT_DIR / job["file_path"]).resolve()
        if not path.is_relative_to(Path(cfg.UPLOAD_DIR).resolve()) or not path.is_file():
            raise ValueError("The upload file is missing. Send the file again.")
        context = {key: job[key] for key in ("user_id", "thread_id", "project_id", "document_id")}
        result = rag.add_document_to_rag(str(path), job["thread_id"], job["user_id"] or None,
                                         project_id=job["project_id"] or None, document_id=document_id,
                                         publish=False, upload_job=job, job_context=context)
        locale = job.get("ui_locale", cfg.DEFAULT_UI_LOCALE)
        with rag.mutation_lock:
            upload_jobs.assert_owner(job)
            if job["project_id"]:
                register_project_file(job["project_id"], document_id, job["thread_id"], job["filename"],
                                      str(path), path.suffix.lower().lstrip("."), job["user_id"])
            status = result["summary_status"]
            if status == "partial":
                message = result["summary_text"] + "\n\n" + gettext(
                    "Request a summary of this file again to continue; you do not need to upload it again.",
                    locale=locale)
            else:
                rag.publish_document(document_id)
                message = gettext("Uploaded %(filename)s. Chunks created: %(count)s.", locale=locale) % {
                    "filename": result["filename"], "count": result["chunks"]}
            outcome = {"success": True, "status": status, "document_id": document_id,
                       "source": result["filename"], "message": message}
            upload_jobs.finish_upload(job, outcome)
