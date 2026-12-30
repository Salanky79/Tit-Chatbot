"""Copy the stopped local Chroma collection to the local HTTP server, preserving vectors."""

import argparse
import json
from itertools import islice

import numpy as np
from pathlib import Path

import chromadb

import config as cfg
from scripts.migrate_rag_jobs import portable_path


def snapshot_collection(source, backup: Path) -> int:
    """Export every record before the destination receives its first write."""
    backup.parent.mkdir(parents=True, exist_ok=True)
    count = source.count()
    with backup.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps({"name": source.name, "metadata": source.metadata,
                                 "configuration": source.configuration, "count": count}) + "\n")
        for offset in range(0, count, 100):
            rows = source.get(limit=100, offset=offset, include=["documents", "metadatas", "embeddings"])
            for index, record_id in enumerate(rows["ids"]):
                metadata = dict(rows["metadatas"][index] or {})
                if metadata.get("file_path"):
                    metadata["file_path"] = portable_path(metadata["file_path"])
                stream.write(json.dumps({"id": record_id, "document": rows["documents"][index],
                                         "metadata": metadata,
                                         "embedding": rows["embeddings"][index].tolist()}) + "\n")
        stream.flush()
        import os
        os.fsync(stream.fileno())
    if source.count() != count:
        raise RuntimeError("Source changed during export. Stop all writers and export again.")
    return count


def verify_records(collection, rows: list[dict]) -> None:
    saved = collection.get(ids=[row["id"] for row in rows],
                           include=["documents", "metadatas", "embeddings"])
    positions = {record_id: index for index, record_id in enumerate(saved["ids"])}
    for row in rows:
        index = positions.get(row["id"])
        if (index is None or saved["documents"][index] != row["document"]
                or saved["metadatas"][index] != row["metadata"]
                or not np.allclose(saved["embeddings"][index], row["embedding"], atol=1e-7, rtol=1e-6)):
            raise RuntimeError("Destination verification failed. The original database is retained.")


def import_snapshot(backup: Path, client) -> int:
    with backup.open(encoding="utf-8") as stream:
        header = json.loads(next(stream))
        expected_ids = {json.loads(line)["id"] for line in stream}
    if len(expected_ids) != header["count"]:
        raise ValueError("Snapshot count or document IDs are invalid.")
    target = client.get_or_create_collection(header["name"], metadata=header["metadata"],
                                             configuration=header["configuration"], embedding_function=None)
    existing_ids = set(target.get(include=[])["ids"])
    if not existing_ids.issubset(expected_ids):
        raise ValueError("Destination contains unrelated records. Inspect it before importing.")
    if target.configuration["hnsw"]["space"] != header["configuration"]["hnsw"]["space"]:
        raise ValueError("Destination uses a different distance function.")
    count = 0
    with backup.open(encoding="utf-8") as stream:
        next(stream)
        while lines := list(islice(stream, 100)):
            rows = [json.loads(line) for line in lines]
            existing = [row for row in rows if row["id"] in existing_ids]
            if existing:
                verify_records(target, existing)
            missing = [row for row in rows if row["id"] not in existing_ids]
            if missing:
                target.upsert(ids=[row["id"] for row in missing],
                              documents=[row["document"] for row in missing],
                              metadatas=[row["metadata"] for row in missing],
                              embeddings=[row["embedding"] for row in missing])
            verify_records(target, rows)
            count += len(rows)
    if count != header["count"] or target.count() != count:
        raise RuntimeError("Record count verification failed.")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source_options = parser.add_mutually_exclusive_group(required=True)
    source_options.add_argument("--backup", type=Path)
    source_options.add_argument("--import-backup", type=Path, help="resume a verified partial import")
    parser.add_argument("--apply", action="store_true", help="import after completing the backup")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    backup = args.backup or args.import_backup
    if args.import_backup and not args.apply:
        parser.error("--import-backup requires --apply")
    if args.backup:
        source = chromadb.PersistentClient(path=cfg.CHROMA_DIR).get_collection(cfg.CHROMA_COLLECTION,
                                                                              embedding_function=None)
        count = snapshot_collection(source, backup)
    if args.apply:
        count = import_snapshot(backup, chromadb.HttpClient(host=args.host, port=args.port))
    print({"records": count, "backup": str(backup), "imported": args.apply})
