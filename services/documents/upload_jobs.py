"""Upload identity and ownership; summarization uses the existing summary jobs."""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

import config as cfg
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from storage.mongo_client import get_collection
from services.localization.i18n import gettext
from services.documents.mutations import serialized_mutation

COLLECTION = "job_reloading"
IDENTITY_FIELDS = ("user_id", "thread_id", "project_id", "filename", "content_sha256")
LEASE_SECONDS = 90


def now() -> datetime:
    return datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def ensure_upload_indexes() -> None:
    collection = get_collection(COLLECTION)
    if ("upload_jobs" in collection.database.list_collection_names()
            and collection.database["upload_jobs"].count_documents({}, limit=1)):
        raise RuntimeError("Run python -m scripts.migrate_rag_jobs before starting the services.")
    collection.create_index([(name, 1) for name in IDENTITY_FIELDS], unique=True)
    collection.create_index([("status", 1), ("created_at", 1)])
    collection.create_index([("status", 1), ("dispatched_at", 1)])
    collection.create_index("document_id", unique=True)
    collection.create_index("expires_at", expireAfterSeconds=0)


def content_digest(contents: bytes) -> str:
    """Fingerprint original bytes without parsing, OCR, embeddings or model calls."""
    return hashlib.sha256(contents).hexdigest()


def file_digest(path: Path) -> str:
    """Read a stored file incrementally during migration or explicit retry."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _identity(context: dict, filename: str, digest: str) -> dict:
    return {"user_id": str(context.get("user_id") or ""), "thread_id": str(context.get("thread_id") or ""),
            "project_id": str(context.get("project_id") or ""), "filename": filename, "content_sha256": digest}


def _file_path(document_id: str, filename: str) -> Path:
    return Path(cfg.UPLOAD_DIR) / f"{document_id}_{filename.replace(' ', '_')}"


def lease_expired(job: dict) -> bool:
    deadline = job.get("lease_until")
    return deadline is None or deadline.replace(tzinfo=timezone.utc) <= now()


def live_filter() -> dict:
    return {"$or": [{"expires_at": {"$exists": False}}, {"expires_at": {"$gt": now()}}]}

def open_upload(context: dict, filename: str, digest: str, *, file_id: str | None = None) -> dict:
    ensure_upload_indexes()
    key = _identity(context, filename, digest)

    document_id = file_id or str(uuid4())
    timestamp = now()

    # status = queued, celery_task_id: mã tác vụ
    fields = {
        "document_id": document_id,
        "file_path": str(_file_path(document_id, filename)),
        "ui_locale": context.get("ui_locale", cfg.DEFAULT_UI_LOCALE),
        "status": "queued", "result": None,
        "error": None, "created_at": timestamp, "updated_at": timestamp,
        "celery_task_id": str(uuid4()), "dispatched_at": None,
    }
    if isinstance(context.get("expires_at"), datetime):
        fields["expires_at"] = context["expires_at"]
    collection = get_collection(COLLECTION)
    # TTL deletion is asynchronous; an expired identity must not block a new upload.
    collection.delete_many({**key, "expires_at": {"$lte": timestamp}})
    try:
        return collection.find_one_and_update(
            key, {"$setOnInsert": fields},
            upsert=True, return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        row = collection.find_one(key)
        if row is None:
            raise
        return row

# Để tránh tình trạng ghi file được một nửa rồi gặp lỗi, nhưng trên ổ đĩa vẫn có file mang tên chính thức.
def save_file(path: Path, contents: bytes) -> None:
    """Publish only complete files; both processes use the same upload root."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream: # tạo file mới nếu chưa có và ghi dữ liệu dạng byte
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path) # chuyển sang file thật
    finally:
        temporary.unlink(missing_ok=True)

@serialized_mutation
def submit_upload(context: dict, filename: str, contents: bytes) -> dict:
    """Commit the file before exposing queued work. A duplicate joins its winner."""
    digest = content_digest(contents) # tính content-hash của file (SHA-256 từ byte gốc của file)
    key = _identity(context, filename, digest)
    collection = get_collection(COLLECTION) # collection job_reloading
    ensure_upload_indexes() # đảm báo có thứ tự index

    job = collection.find_one({**key, **live_filter()}) # thêm điều kiện chưa hết hạn
    if job is None:
        file_id = str(uuid4()) # doc_id
        path = _file_path(file_id, filename)
        save_file(path, contents) # lưu vào đường dẫn để worker có thể đọc sau đó

        job = open_upload(context, filename, digest, file_id=file_id)
        if job["document_id"] != file_id:
            path.unlink(missing_ok=True)
    
    retryable = job["status"] in {"error", "interrupted", "partial"}
    if job["status"] == "running":
        retryable = lease_expired(job)

    if retryable:
        path = Path(job["file_path"])
        if not path.is_absolute():
            path = cfg.PROJECT_DIR / path
        if not path.resolve().is_relative_to(Path(cfg.UPLOAD_DIR).resolve()):
            raise ValueError("Invalid upload path.")
        # The unique key includes the digest. A racing retry writes identical bytes.
        if not path.is_file() or file_digest(path) != digest:
            save_file(path, contents)
        collection.update_one({**key, "_id": job["_id"], "status": job["status"],
                               "updated_at": job["updated_at"], **live_filter()},
                              {"$set": {"status": "queued", "updated_at": now(), "result": None, "error": None,
                                        "celery_task_id": str(uuid4()), "dispatched_at": None},
                               "$unset": {"worker_token": "", "lease_until": ""}})
        job = get_upload(job["document_id"])
        if job is None or any(job[field] != value for field, value in key.items()):
            raise ValueError("The upload is no longer available in this conversation.")
    return job


def get_upload(document_id: str) -> dict | None:
    return get_collection(COLLECTION).find_one({"document_id": document_id, **live_filter()})

# thử nhận quyền xử lý một job trong mongoDB
def claim_upload(document_id: str | None = None, *, retry: bool = False,
                 task_id: str | None = None) -> dict | None:
    timestamp = now()
    statuses = ["queued", "interrupted"]
    if retry:
        statuses += ["partial", "error"]
    query = {"status": "queued", **live_filter()}
    if document_id is not None:
        # Trạng thái cho phép nhận xử lý: queued, interrupted, hoặc running nhưng lease đã hết hạ
        query = {"document_id": document_id, "$and": [live_filter(), {"$or": [
            {"status": {"$in": statuses}},
            {"status": "running", "lease_until": {"$lte": timestamp}},
        ]}]}
    if task_id is not None:
        query["celery_task_id"] = task_id
    return get_collection(COLLECTION).find_one_and_update(query, {"$set": {
        "status": "running", "worker_token": str(uuid4()),
        "lease_until": timestamp + timedelta(seconds=LEASE_SECONDS), # cấp lease
        "result": None, "error": None, "updated_at": timestamp,
    }}, sort=[("created_at", 1), ("_id", 1)], return_document=ReturnDocument.AFTER)


class UploadOwnershipLost(RuntimeError):
    pass


def owner_filter(job: dict) -> dict:
    return {"document_id": job["document_id"], "worker_token": job["worker_token"],
            "project_id": job["project_id"],
            "status": "running", "lease_until": {"$gt": now()}, **live_filter()}


def assert_owner(job: dict) -> None:
    if not get_collection(COLLECTION).find_one(owner_filter(job), {"_id": 1}):
        raise UploadOwnershipLost("Upload no longer belongs to this worker.")


def renew_upload(job: dict) -> None:
    updated = get_collection(COLLECTION).update_one(owner_filter(job), {"$set": {
        "lease_until": now() + timedelta(seconds=LEASE_SECONDS), "updated_at": now(),
    }})
    if not updated.matched_count:
        raise UploadOwnershipLost("Upload no longer belongs to this worker.")


def finish_upload(job: dict, result: dict) -> None:
    updated = get_collection(COLLECTION).update_one(owner_filter(job), {
        "$set": {"status": result["status"], "result": result,
                 "error": None if result.get("success") else result.get("message"), "updated_at": now()},
        "$unset": {"worker_token": "", "lease_until": ""},
    })
    if not updated.matched_count:
        raise UploadOwnershipLost("Upload no longer belongs to this worker.")


def requeue_expired(job: dict) -> dict | None:
    """Fence messages from a dead attempt before dispatching its replacement."""
    query = {"_id": job["_id"], "status": "running", "updated_at": job["updated_at"],
             "lease_until": {"$lte": now()}, **live_filter()}
    return get_collection(COLLECTION).find_one_and_update(query, {
        "$set": {"status": "queued", "celery_task_id": str(uuid4()), "dispatched_at": None,
                 "result": None, "error": None, "updated_at": now()},
        "$unset": {"worker_token": "", "lease_until": ""},
    }, return_document=ReturnDocument.AFTER)


def revoke_uploads(query: dict) -> list[dict]:
    """Retain paths for retrying cleanup after a disk or Chroma failure."""
    collection = get_collection(COLLECTION)
    rows = list(collection.find(query, {"file_path": 1, "project_id": 1}))
    collection.update_many({"_id": {"$in": [row["_id"] for row in rows]}}, {
        "$set": {"status": "interrupted", "result": None, "updated_at": now()},
        "$unset": {"worker_token": "", "lease_until": ""},
    })
    return rows


def finish_revoked_uploads(rows: list[dict]) -> None:
    get_collection(COLLECTION).delete_many({"_id": {"$in": [row["_id"] for row in rows]}})


def mark_ready(document_id: str) -> None:
    """The existing summary tool may complete a quota-paused upload."""
    collection = get_collection(COLLECTION)
    job = collection.find_one({"document_id": document_id, "status": "partial"})
    if job is not None:
        result = dict(job.get("result") or {})
        result.update(success=True, status="completed",
                      message=gettext("Upload completed."))
        collection.update_one({"_id": job["_id"], "status": "partial"},
                              {"$set": {"status": "completed", "result": result, "updated_at": now()}})
