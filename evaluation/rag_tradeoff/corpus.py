"""Pinned original RFC texts and source-anchored questions; no model calls."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def load_corpus(data_dir: Path = DATA) -> tuple[dict, list[dict], dict[str, str]]:
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    questions = json.loads((data_dir / "questions.json").read_text(encoding="utf-8"))
    texts = {}
    for doc in manifest["documents"]:
        path = (data_dir / doc["filename"]).resolve()
        if path.parent != data_dir.resolve():
            raise ValueError("Corpus filenames must remain inside data_dir")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != doc["sha256"]:
            raise ValueError(f"Checksum mismatch: {path.name}")
        if doc["document_id"] in texts:
            raise ValueError("Duplicate corpus document_id")
        # Preserve original LF offsets, including on Windows.
        texts[doc["document_id"]] = raw.decode("utf-8")
    validate_questions(questions, texts)
    return manifest, questions, texts


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def validate_questions(questions: list[dict], texts: dict[str, str]) -> None:
    ids = set()
    for case in questions:
        if case["case_id"] in ids or not case["question"].strip():
            raise ValueError("Duplicate case_id or empty question")
        ids.add(case["case_id"])
        if case["split"] not in {"calibration", "test"}:
            raise ValueError("Unknown split")
        if not case["reference_answer"].strip() or not case["required_points"]:
            raise ValueError("Missing reference answer/required points")
        if bool(case["evidence"]) != case["answerable"]:
            raise ValueError("Answerable cases require original-source evidence")
        for ev in case["evidence"]:
            text = texts[ev["document_id"]]
            start, end = ev["start"], ev["end"]
            if not 0 <= start < end <= len(text) or text[start:end] != ev["quote"]:
                raise ValueError(f"Invalid evidence offsets: {case['case_id']}")


def retrieval_metrics(case: dict, documents: list) -> dict:
    """Cover gold anchors using merged source intervals, not random Chroma IDs.

    Precision here means chunks overlapping annotated anchors. Other useful
    passages may be unannotated, so this is not semantic relevance precision.
    """
    evidence = case["evidence"]
    if not evidence:
        return {"document_recall": None, "evidence_recall": None,
                "all_evidence": None, "anchor_chunk_precision": None,
                "empty_retrieval": not documents}
    gold_ids = {ev["document_id"] for ev in evidence}
    returned_ids = {doc.metadata["document_id"] for doc in documents}
    intervals: dict[str, list[tuple[int, int]]] = {}
    relevant = 0
    for doc in documents:
        doc_id = doc.metadata["document_id"]
        start = doc.metadata["start_index"]
        end = start + len(doc.page_content)
        intervals.setdefault(doc_id, []).append((start, end))
        relevant += any(ev["document_id"] == doc_id and start < ev["end"]
                        and end > ev["start"] for ev in evidence)
    covered = 0
    for ev in evidence:
        cursor = ev["start"]
        for start, end in sorted(intervals.get(ev["document_id"], [])):
            if start > cursor:
                break
            cursor = max(cursor, end)
        covered += cursor >= ev["end"]
    return {"document_recall": len(gold_ids & returned_ids) / len(gold_ids),
            "evidence_recall": covered / len(evidence),
            "all_evidence": covered == len(evidence),
            "anchor_chunk_precision": relevant / len(documents) if documents else 0.0,
            "empty_retrieval": not documents}
