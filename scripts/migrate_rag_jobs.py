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


def migrate(db, *, backup: Path | None = None) -> dict:
    legacy, target = "upload_jobs", upload_jobs.COLLECTION
    names = db.list_collection_names()
    if legacy not in names:
        return {"source": legacy, "target": target, "state": "already migrated" if target in names else "fresh"}
    if target in names:
        raise ValueError("Both collections exist. Inspect them before migration.")
    source = db[legacy]
    changes = []
    for job in source.find({"status": {"$ne": "completed"}}):
        path = (cfg.PROJECT_DIR / job["file_path"]).resolve()
        valid = (path.is_relative_to(Path(cfg.UPLOAD_DIR).resolve()) and path.is_file()
                 and upload_jobs.file_digest(path) == job["content_sha256"])
        if not valid:
            changes.append((job["_id"], "error", "Source missing or changed. Send the file again."))
        elif job["status"] == "running":
            changes.append((job["_id"], "interrupted", "Previous API stopped. Send the file again."))
    report = {"source": legacy, "target": target, "documents": source.count_documents({}),
              "reclassified": len(changes), "state": "preview"}
    if backup is None:
        return report
    write_backup(source, backup, report["documents"])
    # Prepare before rename. A failed run leaves the legacy name and can be retried.
    for key, status, error in changes:
        source.update_one({"_id": key}, {"$set": {"status": status, "error": error, "result": None},
                                         "$unset": {"worker_token": "", "lease_until": ""}})
    source.create_index([("status", 1), ("created_at", 1)])
    source.rename(target, dropTarget=False)
    report.update(state="migrated", backup=str(backup))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", metavar="BACKUP.bson", type=Path,
                        help="save the original documents here and migrate the stopped database")
    print(migrate(get_db(), backup=parser.parse_args().apply))
