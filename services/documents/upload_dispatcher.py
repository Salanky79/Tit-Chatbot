"""Publish durable jobs and await results without occupying the API threadpool."""

import asyncio
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from kombu.exceptions import OperationalError
from redis.exceptions import RedisError

import config as cfg
from services.documents import upload_jobs
from services.documents.celery_app import celery_app

logger = logging.getLogger(__name__)
_waiters = ThreadPoolExecutor(max_workers=cfg.UPLOAD_WAIT_THREADS, thread_name_prefix="upload-result")
_wait_slots = threading.BoundedSemaphore(cfg.UPLOAD_WAIT_THREADS)


class QueueUnavailable(RuntimeError):
    """The durable job can be retrieved again after the queue reconnects."""


def send_upload(job: dict) -> bool:
    if job["status"] != "queued":
        return False
    timestamp = upload_jobs.now()
    collection = upload_jobs.get_collection(upload_jobs.COLLECTION)

    # Điều kiện này tìm đúng job, đúng lần xử lý, vẫn đang chờ, và thỏa một trong hai trường hợp:
    # 1. Chưa ghi nhận lần gửi nào: dispatched_at = None.
    # 2. Mốc gửi trước đã quá cũ: mặc định hơn 30 giây. Job vẫn queued thì được phép gửi lại để phục hồi trường hợp bị bỏ sót.
    query = {"_id": job["_id"], "status": "queued", "celery_task_id": job["celery_task_id"],
             "$or": [{"dispatched_at": None},
                     {"dispatched_at": {"$lt": timestamp - timedelta(seconds=cfg.UPLOAD_RECOVERY_SECONDS)}}]}

    # kiểm tra và cập nhật cùng lúc => tránh race_condition
    reservation = collection.update_one(query, {"$set": {"dispatched_at": timestamp}})
    if not reservation.matched_count:
        return False
    try:
        # API gửi bản tin vào Redis
        # tên tác vụ mà worker cần thực hiện / mã tài liệu / mã celery_task / đưa vào hàng đợi uploads 
        celery_app.send_task("uploads.ingest", args=[job["document_id"]],
                             task_id=job["celery_task_id"], queue="uploads", retry=False)
    except (OperationalError, RedisError, OSError) as exc:
        collection.update_one({"_id": job["_id"], "celery_task_id": job["celery_task_id"],
                               "dispatched_at": timestamp}, {"$set": {"dispatched_at": None}})
        raise QueueUnavailable("Upload saved. The worker queue is reconnecting.") from exc
    return True


def _wait_result(job: dict) -> dict:
    try:
        # MongoDB remains the authority even if the Redis result has expired.
        current = upload_jobs.get_upload(job["document_id"])
        if current and current.get("result"):
            return current["result"]
        celery_app.AsyncResult(job["celery_task_id"]).get(timeout=cfg.UPLOAD_WAIT_SECONDS)
        current = upload_jobs.get_upload(job["document_id"])
        if not current or not current.get("result"):
            raise QueueUnavailable("The upload is no longer available in this conversation.")
        return current["result"]
    except Exception as exc:
        raise QueueUnavailable("Upload accepted. Retrieve the result by sending the same file again.") from exc
    finally:
        _wait_slots.release()


async def wait_upload(job: dict) -> dict:
    if not _wait_slots.acquire(blocking=False):
        raise QueueUnavailable("Upload accepted. All result waiters are busy.")
    # Cancellation of an HTTP request leaves its bounded waiter finishing safely.
    future = asyncio.get_running_loop().run_in_executor(_waiters, _wait_result, job)
    future.add_done_callback(_consume_waiter)
    return await asyncio.shield(future)


def _consume_waiter(future) -> None:
    if not future.cancelled():
        future.exception()


def recover_uploads() -> int:
    """Repair Mongo-to-broker gaps and fence workers whose leases expired."""
    upload_jobs.ensure_upload_indexes()
    collection = upload_jobs.get_collection(upload_jobs.COLLECTION)
    query = {"$and": [upload_jobs.live_filter(), {"$or": [
        {"status": "queued"}, {"status": "running", "lease_until": {"$lte": upload_jobs.now()}},
    ]}]}
    sent = 0
    for job in collection.find(query).sort([("dispatched_at", 1), ("created_at", 1)]).limit(100):
        if job["status"] == "running":
            from services.documents.mutations import mutation_lock
            with mutation_lock():
                job = upload_jobs.requeue_expired(job)
            if job is None:
                continue
        try:
            sent += int(send_upload(job))
        except QueueUnavailable:
            logger.warning("Upload queue unavailable during recovery")
            break
    return sent
