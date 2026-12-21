"""Upload identity and ownership; summarization uses the existing summary jobs."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

import config as cfg
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from storage.mongo_client import get_collection
from services.localization.i18n import gettext

COLLECTION = "upload_jobs"
IDENTITY_FIELDS = ("user_id", "thread_id", "project_id", "filename", "content_sha256")
LEASE_SECONDS = 90


def now() -> datetime:
    return datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def ensure_upload_indexes() -> None:
    collection = get_collection(COLLECTION)
    collection.create_index([(name, 1) for name in IDENTITY_FIELDS], unique=True)
    collection.create_index("document_id", unique=True)
    collection.create_index("expires_at", expireAfterSeconds=0)


def content_digest(contents: bytes) -> str:
    """Fingerprint original bytes without parsing, OCR, embeddings or model calls."""
    return hashlib.sha256(contents).hexdigest()


def live_filter() -> dict:
    return {"$or": [{"expires_at": {"$exists": False}}, {"expires_at": {"$gt": now()}}]}


def open_upload(context: dict, filename: str, digest: str) -> dict:
    ensure_upload_indexes()
    key = {name: str(context.get(name) or "") for name in IDENTITY_FIELDS[:3]}
    key.update(filename=filename, content_sha256=digest)
    document_id = str(uuid4())
    timestamp = now()
    fields = {
        "document_id": document_id,
        "file_path": str(Path(cfg.UPLOAD_DIR) / f"{document_id}_{filename.replace(' ', '_')}"),
        "status": "queued", "result": None,
        "error": None, "created_at": timestamp, "updated_at": timestamp,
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


def get_upload(document_id: str) -> dict | None:
    return get_collection(COLLECTION).find_one({"document_id": document_id, **live_filter()})


def claim_upload(document_id: str, *, retry: bool = False) -> dict | None:
    timestamp = now()
    statuses = ["queued", "interrupted"]
    if retry:
        statuses += ["partial", "error"]
    return get_collection(COLLECTION).find_one_and_update({
        "document_id": document_id, "$and": [live_filter(), {"$or": [
            {"status": {"$in": statuses}},
            {"status": "running", "lease_until": {"$lte": timestamp}},
        ]}],
    }, {"$set": {
        "status": "running", "worker_token": str(uuid4()),
        "lease_until": timestamp + timedelta(seconds=LEASE_SECONDS),
        "result": None, "error": None, "updated_at": timestamp,
    }}, return_document=ReturnDocument.AFTER)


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
    get_collection(COLLECTION).update_one(owner_filter(job), {
        "$set": {"status": result["status"], "result": result,
                 "error": None if result.get("success") else result.get("message"), "updated_at": now()},
        "$unset": {"worker_token": "", "lease_until": ""},
    })


def delete_upload_jobs(query: dict) -> list[str]:
    collection = get_collection(COLLECTION)
    paths = [row["file_path"] for row in collection.find(query, {"file_path": 1})]
    collection.delete_many(query)  # Revoke ownership before deleting derived records.
    return paths


def mark_ready(document_id: str) -> None:
    """The existing summary tool may complete a quota-paused upload."""
    collection = get_collection(COLLECTION)
    job = collection.find_one({"document_id": document_id, "status": "partial"})
    if job is not None:
        result = dict(job.get("result") or {})
        result.update(success=True, status="completed", percent=100,
                      message=gettext("Upload completed."))
        collection.update_one({"_id": job["_id"], "status": "partial"},
                              {"$set": {"status": "completed", "result": result, "updated_at": now()}})
