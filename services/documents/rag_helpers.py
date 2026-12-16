"""File reading, Chroma pagination and small helpers used by the RAG flows."""

import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import docx2txt
from docx2txt.docx2txt import xml2text
import numpy as np
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

import config as cfg
from utils.token_utils import estimate_tokens

logger = logging.getLogger("services.documents.rag")
_LABEL = re.compile(r"\[Source (\d+)(?::[^\]]*)?\]")


def where_all(*clauses: dict) -> dict:
    clauses = [clause for clause in clauses if clause]
    if len(clauses) == 1:
        return clauses[0]
    return {"$and": clauses}


def iter_records(collection, where: dict, include: list[str]) -> Iterator[dict[str, Any]]:
    """Visit every matching row; batch size is an I/O limit, never a result cap."""
    offset = 0
    while True:
        rows = collection.get(where=where, include=include,
                              limit=cfg.RAG_SCAN_BATCH_SIZE, offset=offset)
        ids = rows.get("ids") or []
        for index, record_id in enumerate(ids):
            record = {"id": record_id}
            for key in include:
                values = rows.get(key)
                record[key] = values[index] if values is not None else None
            yield record
        if len(ids) < cfg.RAG_SCAN_BATCH_SIZE:
            break
        offset += len(ids)


def cosine_score(query: np.ndarray, embedding) -> float:
    vector = np.asarray(embedding, dtype=np.float32)
    if vector.shape != query.shape or not np.isfinite(vector).all():
        raise ValueError("Stored embedding does not match the current query model.")
    denominator = float(np.linalg.norm(vector) * np.linalg.norm(query))
    return float(np.clip(np.dot(query, vector) / denominator, -1, 1)) if denominator else 0.0


def _read_pdf(file_path: str, filename: str, thread_id: str, user_id: str | None = None) -> list[Document]:
    """Extract each PDF page, falling back to OCR for scanned/sparse pages."""
    reader = PdfReader(file_path)
    docs: list[Document] = []
    ocr_pdf = None

    try:
        try:
            min_native_chars = int(os.getenv("PDF_OCR_TRIGGER_CHARS", str(cfg.OCR_MIN_TEXT_CHARS)))
        except ValueError:
            min_native_chars = cfg.OCR_MIN_TEXT_CHARS
        try:
            ocr_dpi = int(os.getenv("PDF_OCR_DPI", str(cfg.OCR_DPI))) # Độ phân giải DPI cho OCR, mặc định 300 DPI. Tăng DPI có thể cải thiện độ chính xác nhận dạng ký tự nhưng cũng làm chậm quá trình OCR và tăng kích thước dữ liệu.
        except ValueError:
            ocr_dpi = cfg.OCR_DPI
        ocr_languages = os.getenv("PDF_OCR_LANGUAGES", cfg.OCR_LANGUAGES)

        for page_num, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()

            # Scanned pages usually have no text layer. Sparse text can also
            # indicate a scanned page with only a selectable header/footer.
            if len(text) < min_native_chars:
                if ocr_pdf is None:
                    try:
                        import pymupdf
                        ocr_pdf = pymupdf.open(file_path)
                    except Exception as exc:
                        raise RuntimeError(
                            "This PDF page needs OCR, but PyMuPDF could not be opened. "
                            "Install the Python dependency 'pymupdf'."
                        ) from exc

                try:
                    ocr_page = ocr_pdf[page_num - 1]
                    # Empty PDF pages have nothing for OCR to recognize. Avoid
                    # requiring Tesseract for pages with no text or visual data.
                    if (
                        not text
                        and not ocr_page.get_images(full=True) # ảnh
                        and not ocr_page.get_drawings() # hình vẽ vector
                    ):
                        continue
                    text_page = ocr_page.get_textpage_ocr( # yêu cầu PyMuPDF thực hiện nhận dạng ký tự trên trang
                        language=ocr_languages,
                        dpi=ocr_dpi,
                        full=True, # scan toàn bộ trang, không chỉ vùng văn bản
                        tessdata=os.getenv("TESSDATA_PREFIX") or None,
                    )
                    ocr_text = ocr_page.get_text("text", textpage=text_page).strip()
                except Exception as exc:
                    raise RuntimeError(
                        f"OCR failed on page {page_num} of '{filename}'. "
                        f"Check that Tesseract and its language data ({ocr_languages}) "
                        "are installed and available. "
                        f"Root cause: {exc}"
                    ) from exc

                if ocr_text and len(ocr_text) > len(text):
                    text = ocr_text

            if not text:
                continue  # blank page or no text recognized by OCR

            docs.append(Document(
                page_content=text,
                metadata={
                    "thread_id": thread_id,
                    "user_id": str(user_id) if user_id else "",
                    "source": filename,
                    "page": page_num,
                }
            ))
    finally:
        if ocr_pdf is not None:
            ocr_pdf.close()

    return docs


_WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def _docx_table_text(table: ET.Element, table_number: int) -> str:
    """Keep each cell tied to its column's first-row label, including zero values."""
    rows = []
    for row in table.findall("./w:tr", _WORD_NS):
        before = row.find("./w:trPr/w:gridBefore", _WORD_NS)
        cells = [""] * (int(before.get(f"{{{_WORD_NS['w']}}}val", "0")) if before is not None else 0)
        for cell in row.findall("./w:tc", _WORD_NS):
            value = xml2text(ET.tostring(cell, encoding="unicode")).strip()
            span = cell.find("./w:tcPr/w:gridSpan", _WORD_NS)
            width = int(span.get(f"{{{_WORD_NS['w']}}}val", "1")) if span is not None else 1
            cells.extend([value, *([""] * max(0, width - 1))])
        rows.append(cells)
    if not rows:
        return ""
    headers = rows[0]
    lines = []
    for row_number, cells in enumerate(rows, 1):
        values = []
        for column, value in enumerate(cells):
            label = headers[column] if column < len(headers) else ""
            if not label or headers.count(label) > 1:
                label = f"{label or 'Column'} [{column + 1}]"
            # Keep multi-paragraph cells on one logical line without losing their text.
            value = " / ".join(part.strip() for part in value.splitlines() if part.strip())
            label = " ".join(label.split())
            values.append(f"{label} = {value}")
        lines.append(f"[Table {table_number}, row {row_number}] " + " | ".join(values))
    return "\n".join(lines)


def _docx_text_with_tables(file_path: str) -> str:
    """Preserve body order and header/footer text; render tables as labeled rows."""
    with ZipFile(file_path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
        if root.find(".//w:tbl", _WORD_NS) is None:
            return docx2txt.process(file_path) or ""
        parts = []
        for name in archive.namelist():
            if re.fullmatch(r"word/header\d*\.xml", name):
                parts.append(xml2text(archive.read(name)).strip())
        table_number = 0

        def visit(node):
            nonlocal table_number
            for child in node:
                if child.tag == f"{{{_WORD_NS['w']}}}tbl":
                    table_number += 1
                    parts.append(_docx_table_text(child, table_number))
                elif child.tag == f"{{{_WORD_NS['w']}}}p":
                    parts.append(xml2text(ET.tostring(child, encoding="unicode")).strip())
                else:
                    visit(child)

        body = root.find("w:body", _WORD_NS)
        if body is not None:
            visit(body)
        for name in archive.namelist():
            if re.fullmatch(r"word/footer\d*\.xml", name):
                parts.append(xml2text(archive.read(name)).strip())
        return "\n\n".join(part for part in parts if part)


def _read_docx(file_path: str, filename: str, thread_id: str, user_id: str | None = None) -> list[Document]:
    """Read DOCX with labeled table rows; keep page=1 because Word pages are not parsed."""
    text = _docx_text_with_tables(file_path)
    if not text.strip():
        return []
    return [Document(
        page_content=text,
        metadata={
            "thread_id": thread_id,
            "user_id": str(user_id) if user_id else "",
            "source": filename,
            "page": 1,
        }
    )]


def _read_text(file_path: str, filename: str, thread_id: str, user_id: str | None = None) -> list[Document]:
    """Đọc TXT / MD / PY / CSV – page=1 (file text thuần)."""
    text = Path(file_path).read_text(encoding="utf-8", errors="ignore")
    if not text.strip():
        return []
    return [Document(
        page_content=text,
        metadata={
            "thread_id": thread_id,
            "user_id": str(user_id) if user_id else "",
            "source": filename,
            "page": 1,
        }
    )]


def _load_documents(file_path: str, thread_id: str, user_id: str | None = None) -> list[Document]:
    """Dispatcher – chọn reader đúng theo đuôi file."""
    path = Path(file_path)
    suffix = path.suffix.lower()
    filename = path.name

    if suffix == ".pdf":
        return _read_pdf(file_path, filename, thread_id, user_id=user_id)
    if suffix == ".docx":
        return _read_docx(file_path, filename, thread_id, user_id=user_id)
    if suffix in cfg.TEXT_EXTENSIONS:
        return _read_text(file_path, filename, thread_id, user_id=user_id)

    raise ValueError("Unsupported file type. Upload PDF, DOCX, TXT, MD, PY, or CSV.")


def _split_documents(docs: list[Document]) -> list[Document]:
    """Chia mỗi Document thành nhiều chunk nhỏ hơn.

    Metadata nguồn, phạm vi truy cập và trang được sao chép nguyên vẹn
    sang từng chunk. ``start_index`` giữ thứ tự và xác minh overlap.
    """
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=cfg.RAG_CHUNK_CHARS,
        chunk_overlap=cfg.RAG_OVERLAP_CHARS,
        add_start_index=True,  # thêm 'start_index' vào metadata
    )

    chunks: list[Document] = []
    for doc in docs:
        page_chunks = splitter.split_documents([doc])
        chunks.extend(page_chunks)

    return chunks


def _base_metadata(file_path: str, thread_id: str, user_id: str | None,
                   project_id: str | None, document_id: str, record_type: str) -> dict:
    return {
        "document_id": document_id,
        "record_type": record_type,
        "user_id": str(user_id or ""),
        "thread_id": thread_id,
        "project_id": str(project_id or ""),
        "source": Path(file_path).name,
        "file_path": str(Path(file_path).resolve()),
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }


def _sort_number(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _file_type(metadata: dict) -> str:
    if metadata.get("record_type") == "image":
        return "image"
    return Path(metadata.get("source", "")).suffix.lstrip(".").lower() or "unknown"


def _unlink_upload_paths(file_paths: set[str] | list[str]) -> tuple[int, list[str]]:
    """Safely unlink files under uploads/ with a GC retry for Windows file locks."""
    upload_root = Path(cfg.UPLOAD_DIR).resolve()
    deleted_files = 0
    failed_paths: list[str] = []
    for file_path in file_paths:
        candidate = Path(file_path).resolve()
        if not candidate.is_relative_to(upload_root) or not candidate.is_file():
            continue
        try:
            candidate.unlink()
            deleted_files += 1
        except OSError:
            import gc
            gc.collect()
            try:
                candidate.unlink()
                deleted_files += 1
            except OSError as retry_exc:
                logger.warning("Could not remove uploaded file %s: %s", candidate, retry_exc)
                failed_paths.append(str(candidate))
    return deleted_files, failed_paths


def _content_record_count(metadatas) -> int:
    return sum(1 for meta in metadatas if meta and meta.get("record_type") != "summary")


def _group_evidence(pieces: list[dict], budget: int) -> list[list[dict]]:
    """Keep every passage and its trusted citations together."""
    groups = []
    current = []
    for piece in pieces:
        if estimate_tokens(piece["text"]) > budget:
            raise ValueError("The question leaves too little budget for a complete evidence passage.")
        combined = "\n\n".join(part["text"] for part in [*current, piece])
        if current and estimate_tokens(combined) > budget:
            groups.append(current)
            current = []
        current.append(piece)
    if current:
        groups.append(current)
    return groups


def _restore_citations(output: str, citations: dict[str, str]) -> dict:
    matches = list(_LABEL.finditer(output))
    if not matches:
        raise ValueError("Condensed RAG evidence has no source citation.")
    used = {match.group(1) for match in matches}
    if not used.issubset(citations):
        raise ValueError("Condensed RAG evidence cites an unknown source.")
    text = _LABEL.sub(lambda match: citations[match.group(1)], output)
    return {"text": text.strip(), "citations": {key: citations[key] for key in used}}
