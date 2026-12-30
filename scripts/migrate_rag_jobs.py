"""Offline migration. Preview by default. Apply only after stopping both services."""

import argparse
import hashlib
import os
from pathlib import Path

from bson import BSON, decode_file_iter

import config as cfg
from services.documents import upload_jobs
from storage.mongo_client import get_db


def write_backup(source, path: Path, expected_count: int) -> None:
    """Check the durable BSON copy against the source before changing any document."""
    def digest(documents, output=None):
        checksum = hashlib.sha256()
        count = 0
        for document in documents:
            payload = BSON.encode(document)
            if output is not None:
                output.write(payload)
            checksum.update(payload)
            count += 1
        return count, checksum.digest()

    with path.open("xb") as stream:
        snapshot = digest(source.find().sort("_id", 1), stream)
        stream.flush()
        os.fsync(stream.fileno())
    with path.open("rb") as stream:
        saved = digest(decode_file_iter(stream))
    if (snapshot[0] != expected_count or saved != snapshot
            or digest(source.find().sort("_id", 1)) != snapshot):
        raise RuntimeError("Backup or source changed. Migration stopped before writing MongoDB.")


def portable_path(value: str) -> str:
    """Run on the original host so absolute paths can be checked against uploads."""
    root = Path(cfg.UPLOAD_DIR).resolve()
    path = (cfg.PROJECT_DIR / value).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Stored path is outside the upload directory. Inspect it before migration.")
    return (Path(cfg.UPLOAD_DIR) / path.relative_to(root)).as_posix()


def migrate(db, *, backup: Path | None = None) -> dict:
    legacy, target = "upload_jobs", upload_jobs.COLLECTION
    names = db.list_collection_names()
    legacy_has_data = legacy in names and db[legacy].count_documents({}) > 0
    if legacy_has_data and target in names:
        raise ValueError("Both collections exist. Inspect them before migration.")
    source_name = legacy if legacy in names and target not in names else target
    source = db[source_name]
    changes = []
    for job in source.find():
        fields = {"file_path": portable_path(job["file_path"]),
                  "celery_task_id": job.get("celery_task_id") or str(upload_jobs.uuid4()),
                  "dispatched_at": job.get("dispatched_at")}
        for name in upload_jobs.IDENTITY_FIELDS:
            fields[name] = str(job.get(name) or "")
        if job["status"] == "running":
            if not upload_jobs.lease_expired(job):
                raise RuntimeError("An upload lease is still active. Stop the API and worker before migration.")
            path = cfg.PROJECT_DIR / fields["file_path"]
            valid = path.is_file() and upload_jobs.file_digest(path) == job["content_sha256"]
            fields.update(status="queued" if valid else "error", result=None,
                          error=None if valid else "Source missing or changed. Send the file again.",
                          celery_task_id=str(upload_jobs.uuid4()), dispatched_at=None)
        if any(job.get(key) != value for key, value in fields.items()) or "dispatched_at" not in job:
            changes.append((job["_id"], fields))
    project_changes = [(row["_id"], portable_path(row["path"]))
                       for row in db.project_files.find({"path": {"$exists": True}})]
    project_changes = [(key, path) for key, path in project_changes
                       if db.project_files.find_one({"_id": key})["path"] != path]
    report = {"source": source_name, "target": target, "documents": source.count_documents({}),
              "updated_jobs": len(changes), "updated_project_paths": len(project_changes), "state": "preview"}
    if backup is None:
        return report
    backup.parent.mkdir(parents=True, exist_ok=True)
    write_backup(source, backup, report["documents"])
    project_backup = backup.with_name(backup.stem + "-project-files.bson")
    write_backup(db.project_files, project_backup, db.project_files.count_documents({}))
    for key, fields in changes:
        source.update_one({"_id": key}, {"$set": fields,
                                       "$unset": {"worker_token": "", "lease_until": ""}})
    for key, path in project_changes:
        db.project_files.update_one({"_id": key}, {"$set": {"path": path}})
    source.create_index([(name, 1) for name in upload_jobs.IDENTITY_FIELDS], unique=True)
    source.create_index("document_id", unique=True)
    source.create_index("expires_at", expireAfterSeconds=0)
    source.create_index([("status", 1), ("created_at", 1)])
    source.create_index([("status", 1), ("dispatched_at", 1)])
    if source_name == legacy:
        source.rename(target, dropTarget=False)
    report.update(state="migrated", backup=str(backup), project_backup=str(project_backup))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", metavar="BACKUP.bson", type=Path,
                        help="save the original documents here and migrate the stopped database")
    print(migrate(get_db(), backup=parser.parse_args().apply))
