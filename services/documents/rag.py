import config as cfg
from pathlib import Path
import logging
from collections.abc import Callable
from typing import Any
import numpy as np
from threading import RLock
from uuid import uuid4
from dotenv import load_dotenv
import os
import certifi

load_dotenv()

os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

logger = logging.getLogger(__name__)

from bson import ObjectId

from services.documents.summary_jobs import delete_summary_jobs
from services.documents.summarization import summarize_documents, _invoke_groups_parallel
from services.documents import upload_jobs
from services.llm.rag_embeddings import get_embeddings
from services.documents.rag_helpers import (
    _base_metadata, _content_record_count, _file_type, _group_evidence,
    _load_documents, _restore_citations, _sort_number, _split_documents,
    _unlink_upload_paths, cosine_score, iter_records, where_all,
)
from prompts.rag import EVIDENCE_PROMPT
from services.documents.summary_model import _build_groq_llm
from services.documents.summary_planning import SummarySettings, text_budget
from utils.token_utils import estimate_tokens
from langchain_core.documents import Document


Path(cfg.UPLOAD_DIR).mkdir(exist_ok=True)
Path(cfg.CHROMA_DIR).mkdir(exist_ok=True)


_vectorstore = None
_store_lock = RLock()
# Serialize index writes, publication and destructive operations inside the sole owner.
mutation_lock = RLock()


def get_vectorstore() -> Any:
    """Lazy loader for Chroma vector database."""
    global _vectorstore
    with _store_lock:
        if _vectorstore is None:
            from langchain_chroma import Chroma
            _vectorstore = Chroma(
                collection_name=cfg.CHROMA_COLLECTION,
                embedding_function=get_embeddings(),
                persist_directory=cfg.CHROMA_DIR
            )
    return _vectorstore


def __getattr__(name: str) -> Any:
    """Module-level attribute fallback for backward compatibility (PEP 562)."""
    if name == "vectorstore":
        return get_vectorstore()
    if name == "embeddings":
        return get_embeddings()
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")


class RagCleanupError(RuntimeError):
    """A failed write could not be rolled back; retain the file for cleanup."""


def discard_document_records(document_id: str) -> None:
    """Remove only one upload's vector records, without touching its file."""
    get_vectorstore()._collection.delete(where={"document_id": document_id})


def publish_document(document_id: str) -> None:
    """Publish one summary only after its chunks and external metadata are saved."""
    collection = get_vectorstore()._collection
    rows = collection.get(
        where=where_all({"document_id": document_id}, {"record_type": "summary"}),
        include=["metadatas", "documents"],
    )
    if len(rows["ids"]) != 1:
        raise ValueError("The upload must have exactly one document summary.")
    if not rows["documents"][0].strip():
        raise ValueError("The document summary is incomplete.")
    chunks = collection.get(
        where=where_all({"document_id": document_id}, {"record_type": "chunk"}),
        include=[], limit=1,
    )
    if not chunks["ids"]:
        raise ValueError("The upload has no document chunks.")
    metadata = {**rows["metadatas"][0], "ready": True}
    collection.update(ids=rows["ids"], metadatas=[metadata])


def add_document_to_rag(
    file_path: str,
    thread_id: str,
    user_id: str | None = None,
    *,
    document_id: str | None = None,
    project_id: str | None = None,
    publish: bool = True,
    job_context: dict[str, str] | None = None,
    on_stage: Callable[[str], None] | None = None,
    upload_job: dict | None = None,
) -> dict:
    """Auto-call the existing summarizer; retain quota-interrupted uploads."""
    document_id = document_id or str(uuid4())
    write_progress = on_stage or (lambda stage: None)
    write_progress("extracting")
    raw_docs = _load_documents(file_path, thread_id, user_id=user_id)
    if not raw_docs:
        raise ValueError("No text could be extracted from this file.")
    base = _base_metadata(file_path, thread_id, user_id, project_id, document_id, "chunk")
    for doc in raw_docs:
        doc.metadata = {**base, "page": doc.metadata.get("page", 1)}
    write_progress("chunking")
    chunks = _split_documents(raw_docs)
    if not chunks:
        raise ValueError("File has content but could not be split into chunks.")
    store = None
    try:
        write_progress("summarizing")
        summary = summarize_documents(chunks, job_context=job_context)
        if not summary.text.strip():
            raise ValueError("The document summary is empty.")
        # Completed groups already live in the existing MongoDB checkpoints.
        # A partial draft can exceed the embedding limit; keep only a pending slot.
        summary_doc = Document(page_content=summary.text if summary.status == "completed" else "", metadata={
            **base, "record_type": "summary", "ready": False,
        })
        write_progress("indexing")
        store = get_vectorstore()
        records = [*chunks, summary_doc]
        with mutation_lock:
            if upload_job:
                upload_jobs.assert_owner(upload_job)
                # Also removes old random IDs from an interrupted pre-migration upload.
                discard_document_records(document_id)
            for start in range(0, len(records), cfg.RAG_SCAN_BATCH_SIZE):
                if upload_job:
                    upload_jobs.assert_owner(upload_job)
                store.add_documents(records[start:start + cfg.RAG_SCAN_BATCH_SIZE])
        if publish and summary.status == "completed":
            write_progress("publishing")
            publish_document(document_id)
    except Exception as exc:
        if upload_job is not None:
            raise
        try:
            if store is not None:
                discard_document_records(document_id)
            if job_context:
                delete_summary_jobs({"document_id": document_id})
        except Exception:
            logger.exception("Could not roll back RAG upload %s", document_id)
            raise RagCleanupError("Upload indexing failed; its file was retained for cleanup.") from exc
        raise
    return {
        "filename": Path(file_path).name,
        "chunks": len(chunks),
        "pages": len({doc.metadata["page"] for doc in raw_docs}),
        "summary_status": summary.status,
        "summary_text": summary.text,
    }


def _scope_candidates(thread_id: str, user_id: str | None, project_id: str | None,
                      current_chat_only: bool):
    if project_id:
        conditions = [{"project_id": str(project_id)}]
        if current_chat_only:
            conditions.append({"thread_id": thread_id})
        return [(where_all(*conditions), False)]
    conditions = [{"project_id": ""}, {"thread_id": thread_id},
                  {"user_id": str(user_id or "")}]
    scopes = [(where_all(*conditions), False)]
    if user_id:
        scopes.append((where_all({"project_id": ""}, {"user_id": str(user_id)}), True))
    return scopes


def _available_summaries(thread_id, user_id, project_id, current_chat_only, filters=()):
    collection = get_vectorstore()._collection
    for scope, _ in _scope_candidates(thread_id, user_id, project_id, current_chat_only):
        rows = list(iter_records(collection, where_all(
            scope, {"record_type": "summary"}, *filters,
        ), ["metadatas"]))
        if rows:
            return rows, scope
    return [], {}


def resolve_chat_attachments(
    attachments: list[dict[str, str]], thread_id: str,
    user_id: str | None = None, project_id: str | None = None,
) -> list[dict[str, str]]:
    """Resolve IDs against this chat's scope; never trust client titles or types."""
    if not attachments:
        return []
    ids = list(dict.fromkeys(item["document_id"] for item in attachments))
    conditions = [
        {"thread_id": thread_id}, {"project_id": str(project_id or "")},
        {"document_id": {"$in": ids}}, {"record_type": {"$in": ["summary", "image"]}},
    ]
    if not project_id:
        conditions.append({"user_id": str(user_id or "")})
    rows = list(iter_records(get_vectorstore()._collection, where_all(*conditions), ["metadatas"]))
    records = {}
    for row in rows:
        metadata = row["metadatas"]
        document_id = metadata["document_id"]
        if document_id in records:
            raise ValueError("An attachment has ambiguous records.")
        if metadata["record_type"] == "summary" and not metadata.get("ready"):
            raise ValueError("An attached document is not ready. Complete its summary before sending the question.")
        records[document_id] = {
            "document_id": document_id, "source": metadata["source"],
            "kind": "image" if metadata["record_type"] == "image" else "file",
        }
    if any(document_id not in records for document_id in ids):
        raise ValueError("An attachment is unavailable in this conversation.")
    return [records[document_id] for document_id in ids]


def search_rag(
    query: str, thread_id: str, user_id: str | None = None,
    project_id: str | None = None, current_chat_only: bool = False,
    source: str | None = None, document_id: str | None = None,
    document_ids: list[str] | None = None,
) -> tuple[list[Document], bool]:
    """Select documents by summary, then return every chunk above the threshold."""
    if not query.strip() or document_ids == []:
        return [], False
    store = get_vectorstore()
    query_vector = np.asarray(store.embeddings.embed_query(query), dtype=np.float32)
    if query_vector.ndim != 1 or not np.isfinite(query_vector).all() or not np.linalg.norm(query_vector):
        raise ValueError("The embedding model returned an invalid query vector.")
    filters = []
    if source:
        filters.append({"source": source})
    if document_id:
        filters.append({"document_id": document_id})
    if document_ids is not None:
        if not document_ids:
            return [], False
        filters.append({"document_id": {"$in": document_ids}})

    # Prefer the current chat; broaden only to this user's other personal files.
    for scope, cross_thread in _scope_candidates(thread_id, user_id, project_id, current_chat_only):
        scope = where_all(scope, *filters)
        eligible, selected = set(), set()
        summary_filter = where_all(scope, {"record_type": "summary"}, {"ready": True})
        for row in iter_records(store._collection, summary_filter, ["embeddings", "metadatas"]):
            doc_id = row["metadatas"]["document_id"]
            eligible.add(doc_id)
            if source or document_id or document_ids or cosine_score(query_vector, row["embeddings"]) >= cfg.RAG_DOCUMENT_THRESHOLD:
                selected.add(doc_id)
        if not eligible:
            continue

        # A summary can omit a detail. Retry all ready documents in this scope
        # only when the selected documents yield no matching chunks.
        document_groups = [selected or eligible]
        if selected and selected != eligible:
            document_groups.append(eligible)
        for candidate_ids in document_groups:
            chunk_filter = where_all(scope, {"record_type": "chunk"},
                                     {"document_id": {"$in": sorted(candidate_ids)}})
            matches = []
            for row in iter_records(store._collection, chunk_filter, ["embeddings", "metadatas", "documents"]):
                score = cosine_score(query_vector, row["embeddings"])
                if score >= cfg.RAG_CHUNK_THRESHOLD:
                    doc = Document(id=row["id"], page_content=row["documents"], metadata=row["metadatas"])
                    matches.append((score, doc))
            if matches:
                matches.sort(key=lambda match: (-match[0], match[1].id))
                return [doc for score, doc in matches], cross_thread
    return [], False


def get_document_chunks(
    source: str, thread_id: str, user_id: str | None = None, project_id: str | None = None,
    current_chat_only: bool = False, *, document_id: str | None = None,
) -> list[Document]:
    """Read every original chunk in document order for summarization/resume."""
    filters = [{"source": source}]
    if document_id:
        filters.append({"document_id": document_id})
    summaries, scope = _available_summaries(thread_id, user_id, project_id, current_chat_only, filters)
    docs = []
    if summaries:
        document_ids = sorted({row["metadatas"]["document_id"] for row in summaries})
        where = where_all(scope, {"record_type": "chunk"}, {"document_id": {"$in": document_ids}})
        for row in iter_records(get_vectorstore()._collection, where, ["documents", "metadatas"]):
            content = row["documents"]
            if isinstance(content, str) and content.strip():
                docs.append(Document(id=row["id"], page_content=content, metadata=row["metadatas"]))
    if not docs:
        raise ValueError(f'No content found for "{source}". Check the file name or upload the file first.')
    docs.sort(key=lambda doc: (
        _sort_number(doc.metadata.get("page")),
        _sort_number(doc.metadata.get("start_index")),
    ))
    return docs


def complete_document_summary(document_id: str, text: str, thread_id: str,
                              user_id: str | None = None, project_id: str | None = None,
                               current_chat_only: bool = False, *, replace_ready: bool = False) -> None:
    """Complete a pending draft, or explicitly refresh a ready summary in scope."""
    if not text.strip():
        raise ValueError("The document summary is empty.")
    rows, _ = _available_summaries(thread_id, user_id, project_id, current_chat_only,
                                      filters=({"document_id": document_id},))
    if len(rows) != 1:
        raise ValueError("The uploaded document is no longer available in this scope.")
    row = rows[0]
    if row["metadatas"].get("ready") and not replace_ready:
        upload_jobs.mark_ready(document_id)
        return
    store = get_vectorstore()
    store._collection.update(ids=[row["id"]], documents=[text],
                             embeddings=store.embeddings.embed_documents([text]))
    publish_document(document_id)
    upload_jobs.mark_ready(document_id)


def list_text_uploads(
    thread_id: str, user_id: str | None = None, project_id: str | None = None,
    current_chat_only: bool = False,
) -> dict[str, str]:
    """List authorized files, including pending ones the summary tool can resume."""
    rows, _ = _available_summaries(thread_id, user_id, project_id, current_chat_only)
    return {row["metadatas"]["document_id"]: row["metadatas"]["source"] for row in rows}


def prepare_rag_context(query: str, documents: list[Document], model_name: str | None = None,
                        *, cross_thread: bool = False) -> str:
    """Return raw passages or question-specific evidence from all passage groups."""
    # Build citation labels from retrieved records. Display titles/content remain
    # source data; both raw and condensed results are labelled at the model-input boundary.
    pieces = []
    for index, doc in enumerate(documents, start=1):
        label = doc.metadata["source"]
        if doc.metadata.get("page") is not None:
            label += f" – Page {doc.metadata['page']}"
        if cross_thread:
            label += " (từ tài liệu bạn đã tải lên trước đó)"
        citation = f"[Source {index}: {label}]"
        pieces.append({"text": f"{citation}\n{doc.page_content}", "citations": {str(index): citation}})
    if not pieces:
        return "No relevant uploaded document content found."
    text = "\n\n".join(piece["text"] for piece in pieces)
    if estimate_tokens(text) <= cfg.TOOL_RESULT_TOKENS:
        return text
    escaped_query = query.replace("{", "{{").replace("}", "}}")
    template = EVIDENCE_PROMPT.replace("{question}", escaped_query)
    settings = SummarySettings.from_env()
    budget = text_budget(settings.input_tokens, template, "auto", cfg.RAG_EVIDENCE_OUTPUT_TOKENS)
    if budget < 1 or cfg.TOOL_RESULT_TOKENS < cfg.MIN_SUMMARY_BUDGET:
        raise ValueError("The RAG evidence budget is too small.")
    model = _build_groq_llm(model_name, max_tokens=cfg.RAG_EVIDENCE_OUTPUT_TOKENS)
    level = 1
    while True:
        groups = _group_evidence(pieces, budget)
        prompts = [template.format(language="", documents="\n\n".join(piece["text"] for piece in group))
                   for group in groups]
        outputs = _invoke_groups_parallel(prompts, f"rag-evidence:{level}", model, "auto",
                                         settings=settings)
        condensed = []
        for group, output in zip(groups, outputs):
            if output.strip() == "NO_EVIDENCE":
                continue
            citations = {}
            for piece in group:
                citations.update(piece["citations"])
            condensed.append(_restore_citations(output, citations))
        if not condensed:
            return "The retrieved document excerpts do not provide evidence to answer this question."
        condensed_text = "\n\n".join(piece["text"] for piece in condensed)
        answer_context = (f"Evidence extracted from all {len(documents)} retrieved chunks; "
                          "only question-relevant evidence is shown.\n\n" + condensed_text)
        if estimate_tokens(answer_context) <= cfg.TOOL_RESULT_TOKENS:
            return answer_context
        previous_text = "\n\n".join(piece["text"] for piece in pieces)
        if estimate_tokens(condensed_text) >= estimate_tokens(previous_text):
            raise ValueError("RAG evidence could not be reduced within the tool budget.")
        pieces = condensed
        level += 1


def add_image_to_rag(
    file_path: str,
    thread_id: str,
    filename: str,
    user_id: str | None = None,
    *,
    document_id: str | None = None,
    project_id: str | None = None,
) -> dict:
    """Đăng ký ảnh trong RAG với metadata thread và Project."""
    """Register an uploaded image so image tools can find it in this thread."""
    path = Path(file_path).resolve()
    if not path.is_file():
        raise ValueError("Uploaded image could not be found on the server.")
    image_doc = Document(
        page_content=f"Uploaded image: {filename}",
        metadata={**_base_metadata(str(path), thread_id, user_id, project_id,
                                   document_id or str(uuid4()), "image"), "source": filename},
    )
    # sementic search vector store lưu metadata của ảnh để truy xuất theo thread hoặc Project
    get_vectorstore().add_documents([image_doc])
    return {"filename": filename, "images": 1}


def list_admin_documents() -> list[dict[str, Any]]:
    """Lập danh sách tài liệu cho Admin bằng cách gom các chunks của cùng một upload.

    Chroma lưu mỗi chunk thành một bản ghi riêng, còn bảng Admin cần một dòng
    cho mỗi file. Các chunks được nhóm theo ``document_id`` mà upload mới gắn
    vào metadata.

    Trả về metadata phục vụ hiển thị và số chunks của từng tài liệu. Bản ghi
    không có ``document_id`` bị bỏ qua; hệ thống hiện giả định dữ liệu Chroma
    được tạo theo schema upload mới. Hàm đọc metadata của toàn collection; khi
    số tài liệu lớn, nên thay bằng registry tài liệu có phân trang ở storage.
    """
    collection = get_vectorstore()._collection
    # API get trả IDs kèm kết quả; phần listing chỉ cần metadata nên không giữ IDs.
    result = collection.get(include=["metadatas"])
    grouped: dict[str, dict[str, Any]] = {}

    for metadata in result.get("metadatas") or []:
        # Bản ghi không có document_id không thuộc schema Admin hiện tại.
        if not metadata or not metadata.get("source") or not metadata.get("document_id"):
            continue
        document_id = metadata.get("document_id")
        item = grouped.setdefault(document_id, {
            "id": str(document_id),
            "document_id": document_id,
            "source": metadata.get("source", ""),
            "user_id": metadata.get("user_id", "") or None,
            "thread_id": metadata.get("thread_id", "") or None,
            "file_type": _file_type(metadata),
            "uploaded_at": metadata.get("uploaded_at"),
            "chunks": 0,
            "file_path": metadata.get("file_path"),
        })
        # Mỗi metadata record tương ứng một chunk của tài liệu.
        if metadata.get("record_type") != "summary":
            item["chunks"] += 1

    # uploaded_at ISO UTC có thể sắp xếp dạng chuỗi; tên file là tiêu chí phụ.
    return sorted(
        grouped.values(),
        key=lambda item: (item.get("uploaded_at") or "", item["source"].casefold()),
        reverse=True,
    )


def delete_user_documents(user_id: str) -> dict[str, int]:
    """Xóa chunks Chroma và file tải lên thuộc về một user.

    Xóa file trước metadata Chroma để nếu file system lỗi, Admin còn metadata
    làm căn cứ thử dọn lại.
    """
    if not ObjectId.is_valid(user_id):
        raise ValueError("ID người dùng không hợp lệ.")

    user_filter = {"user_id": str(ObjectId(user_id))}
    pending = upload_jobs.RevokedUploads(user_filter)
    collection = get_vectorstore()._collection
    result = collection.get(where=user_filter, include=["metadatas"])
    metadatas = result.get("metadatas") or []
    file_paths = pending.paths(personal_only=True)
    personal_ids = []
    ids = result.get("ids") or []
    for index, metadata in enumerate(metadatas):
        metadata = metadata or {}
        if metadata.get("project_id"):
            continue
        if index < len(ids):
            personal_ids.append(ids[index])
        file_path = metadata.get("file_path")
        if file_path:
            file_paths.add(str(file_path))

    deleted_files, failed_paths = _unlink_upload_paths(file_paths)
    if failed_paths:
        raise RuntimeError(
            "Không thể xóa một số file tải lên; dữ liệu Chroma được giữ lại để thử lại."
        )

    chunk_count = _content_record_count(meta for meta in metadatas if meta and not meta.get("project_id"))
    if personal_ids:
        collection.delete(ids=personal_ids)
    delete_summary_jobs({"context.user_id": user_filter["user_id"], "context.project_id": None})
    pending.finish()
    return {"chunks_deleted": chunk_count, "files_deleted": deleted_files}


def delete_thread_documents(thread_id: str) -> dict[str, int]:
    """Xóa chunks Chroma và file tải lên gắn với một thread_id cụ thể."""
    if not thread_id:
        return {"chunks_deleted": 0, "files_deleted": 0}

    thread_filter = {"thread_id": str(thread_id)}
    pending = upload_jobs.RevokedUploads(thread_filter)
    delete_summary_jobs({"context.thread_id": str(thread_id)})
    collection = get_vectorstore()._collection
    result = collection.get(where=thread_filter, include=["metadatas"])
    metadatas = result.get("metadatas") or []
    file_paths = pending.paths()
    for metadata in metadatas:
        metadata = metadata or {}
        file_path = metadata.get("file_path")
        if file_path:
            file_paths.add(str(file_path))

    deleted_files, failed_paths = _unlink_upload_paths(file_paths)
    if failed_paths:
        raise RuntimeError("Could not remove all document files.")

    chunk_count = _content_record_count(metadatas)
    if result.get("ids"):
        document_ids = {meta["document_id"] for meta in metadatas if meta and meta.get("document_id")}
        delete_summary_jobs({"document_id": {"$in": list(document_ids)}})
        collection.delete(where=thread_filter)

    pending.finish()
    return {"chunks_deleted": chunk_count, "files_deleted": deleted_files}


def delete_project_document(project_id: str, document_id: str) -> dict[str, int]:
    """Xóa một file Project cùng các vector chunks của file đó."""
    if not project_id or not document_id:
        return {"chunks_deleted": 0, "files_deleted": 0}
    where_filter = {"$and": [{"project_id": str(project_id)}, {"document_id": str(document_id)}]}
    pending = upload_jobs.RevokedUploads({"project_id": str(project_id), "document_id": str(document_id)})
    collection = get_vectorstore()._collection
    result = collection.get(where=where_filter, include=["metadatas"])
    metadatas = result.get("metadatas") or []
    paths = {
        str(metadata["file_path"])
        for metadata in metadatas if metadata and metadata.get("file_path")
    }
    paths.update(pending.paths())
    deleted_files, failed_paths = _unlink_upload_paths(paths)
    if failed_paths:
        raise RuntimeError("Could not delete project file from disk; Chroma chunks were kept.")
    chunk_count = _content_record_count(metadatas)
    delete_summary_jobs({"document_id": document_id, "context.project_id": str(project_id)})
    if result.get("ids"):
        collection.delete(where=where_filter)
    pending.finish()
    return {"chunks_deleted": chunk_count, "files_deleted": deleted_files}


def delete_project_documents(project_id: str) -> dict[str, int]:
    """Xóa toàn bộ file và vector chunks thuộc một Project."""
    if not project_id:
        return {"chunks_deleted": 0, "files_deleted": 0}
    where_filter = {"project_id": str(project_id)}
    pending = upload_jobs.RevokedUploads(where_filter)
    collection = get_vectorstore()._collection
    result = collection.get(where=where_filter, include=["metadatas"])
    metadatas = result.get("metadatas") or []
    paths = {
        str(metadata["file_path"])
        for metadata in metadatas if metadata and metadata.get("file_path")
    }
    paths.update(pending.paths())
    deleted_files, failed_paths = _unlink_upload_paths(paths)
    if failed_paths:
        raise RuntimeError("Could not remove all document files.")
    chunk_count = _content_record_count(metadatas)
    delete_summary_jobs({"context.project_id": str(project_id)})
    if result.get("ids"):
        collection.delete(where=where_filter)
    pending.finish()
    return {"chunks_deleted": chunk_count, "files_deleted": deleted_files}


def delete_admin_document(document_key: str) -> bool:
    """Xóa tài liệu bằng metadata filter mà không tải toàn collection vào Python.

    ``document_key`` là ``document_id`` được gắn lên mọi chunk của lần upload.
    Hàm chỉ đọc metadata của tối đa một chunk để lấy đường dẫn file, sau đó yêu
    cầu Chroma xóa tất cả chunks khớp ID. Vì vậy lượng dữ liệu trả về Python
    không tăng theo kích thước của toàn collection.

    File vật lý chỉ bị xóa nếu metadata có đường dẫn và đường dẫn sau khi
    resolve vẫn nằm dưới thư mục ``uploads``.

    Returns:
        ``True`` nếu tìm thấy tài liệu và gửi yêu cầu xóa chunks; ``False`` nếu
        không có chunk nào mang ``document_key``.

    Lưu ý: file system và Chroma không hỗ trợ một transaction chung. Vì file
    được xóa trước, lỗi xảy ra trong bước xóa Chroma có thể để lại chunks mồ côi.
    """
    collection = get_vectorstore()._collection
    where_filter = {"document_id": document_key}

    # Lấy duy nhất một metadata record: mọi chunk cùng upload chia sẻ file_path.
    # get() luôn trả IDs; nếu không có ID thì document_key không tồn tại trong Chroma.
    result = collection.get(
        where=where_filter,
        limit=1,
        include=["metadatas"],
    )
    pending = upload_jobs.RevokedUploads(where_filter)
    if not result.get("ids") and not pending.rows:
        return False
    paths = pending.paths()
    for metadata in result.get("metadatas") or []:
        if metadata and metadata.get("file_path"):
            paths.add(metadata["file_path"])
    _, failed = _unlink_upload_paths(paths)
    if failed:
        raise RuntimeError("Could not remove the uploaded file.")
    delete_summary_jobs({"document_id": document_key})
    from storage.mongo_client import get_collection
    get_collection("project_files").delete_many({"document_id": document_key})
    if result.get("ids"):
        collection.delete(where=where_filter)
    pending.finish()
    return True


def migrate_thread_documents_to_project(
    thread_id: str,
    project_id: str,
) -> list[dict[str, str]]:
    """Cập nhật metadata ChromaDB để chia sẻ tài liệu của một chat cá nhân sang Project.

    Khi đưa một cuộc trò chuyện cá nhân vào Project, toàn bộ vector chunks (tài liệu và ảnh)
    đã upload trong thread đó được gắn ``project_id`` của Project đích.
    Hàm trả về danh sách file duy nhất (kèm ``document_id``, ``filename``, ``path``, ``file_type``)
    để API đăng ký vào collection ``project_files``.
    """
    if not thread_id or not project_id:
        return []

    jobs = upload_jobs.get_collection(upload_jobs.COLLECTION)
    jobs.update_many({"thread_id": str(thread_id), "status": "running"}, {
        "$set": {"status": "interrupted", "project_id": str(project_id)},
        "$unset": {"worker_token": "", "lease_until": ""},
    })
    jobs.update_many({"thread_id": str(thread_id)}, {"$set": {"project_id": str(project_id)}})
    collection = get_vectorstore()._collection
    result = collection.get(where={"thread_id": str(thread_id)}, include=["metadatas"])
    ids = result.get("ids") or []
    metadatas = result.get("metadatas") or []
    if not ids:
        delete_summary_jobs({"context.thread_id": str(thread_id), "context.project_id": None})
        return []

    updated_ids: list[str] = []
    updated_metadatas: list[dict[str, Any]] = []
    files_by_doc_id: dict[str, dict[str, str]] = {}

    for index, chunk_id in enumerate(ids):
        raw_meta = metadatas[index] if index < len(metadatas) else {}
        meta = dict(raw_meta or {})
        raw_path = str(meta.get("file_path") or "")
        doc_id = str(
            meta.get("document_id")
            or (Path(raw_path).stem if raw_path else "")
            or meta.get("source")
            or chunk_id
        )
        # Gắn phạm vi Project để các thành viên khác tìm/tóm tắt được bằng bộ lọc project_id.
        meta["project_id"] = str(project_id)
        meta["document_id"] = doc_id

        updated_ids.append(chunk_id)
        updated_metadatas.append(meta)

        if doc_id not in files_by_doc_id:
            files_by_doc_id[doc_id] = {
                "document_id": doc_id,
                "filename": str(meta.get("source") or Path(raw_path).name or "uploaded_file"),
                "path": raw_path,
                "file_type": _file_type(meta),
            }

    if updated_ids:
        collection.update(ids=updated_ids, metadatas=updated_metadatas)
        delete_summary_jobs({"document_id": {"$in": list(files_by_doc_id)}, "context.project_id": None})

    return list(files_by_doc_id.values())


def get_image_record(
    document_id: str, thread_id: str, user_id: str | None = None,
    project_id: str | None = None, current_chat_only: bool = False,
) -> dict | None:
    """Resolve an image ID only inside the caller's authorized retrieval scopes."""
    for scope, _ in _scope_candidates(thread_id, user_id, project_id, current_chat_only):
        rows = get_vectorstore()._collection.get(
            where=where_all(scope, {"record_type": "image"}, {"document_id": document_id}),
            include=["metadatas"],
        )
        metadata = rows.get("metadatas") or []
        if len(metadata) > 1:
            raise ValueError("Multiple image records have the same document ID.")
        if metadata:
            return metadata[0]
    return None


def list_uploaded_images(
    thread_id: str,
    user_id: str | None = None,
    project_id: str | None = None,
    current_chat_only: bool = False,
) -> list[dict]:
    """Liệt kê ảnh trong thread hoặc phạm vi Project hiện tại."""
    """Return image metadata for one conversation, falling back to user images."""
    conditions = ([{"project_id": str(project_id)}] if project_id else [{"project_id": ""}, {"thread_id": thread_id}]) + [{"record_type": "image"}]
    if project_id and current_chat_only:
        conditions.append({"thread_id": thread_id})
    if user_id and not project_id:
        conditions.append({"user_id": str(user_id)})

    where_filter = {"$and": conditions}

    result = get_vectorstore()._collection.get(
        where=where_filter,
        include=["metadatas"],
    )
    metadatas = result.get("metadatas") or []

    # Fallback: Nếu thread hiện tại chưa có ảnh nào nhưng có user_id, tìm các ảnh user từng upload
    if not metadatas and user_id and not project_id:
        where_filter = {"$and": [
            {"user_id": str(user_id)},
            {"record_type": "image"},
            {"project_id": ""},
        ]}
        result = get_vectorstore()._collection.get(
            where=where_filter,
            include=["metadatas"],
        )
        metadatas = result.get("metadatas") or []

    images = {}
    for metadata in metadatas:
        if metadata and metadata.get("source") and metadata.get("file_path"):
            images[(metadata["source"], metadata["file_path"])] = {
                "source": metadata["source"],
                "image_path": metadata["file_path"],
                "document_id": metadata.get("document_id", ""),
                "thread_id": metadata.get("thread_id", ""),
            }
    return sorted(images.values(), key=lambda item: item["source"].casefold())


def search_context(query: str, thread_id: str, user_id: str | None, project_id: str | None,
                   model: str, **filters) -> str:
    documents, cross_thread = search_rag(query, thread_id, user_id, project_id, **filters)
    return prepare_rag_context(query, documents, model, cross_thread=cross_thread)


def summarize_upload(source: str, document_id: str, thread_id: str, user_id: str | None,
                     project_id: str | None, model: str, target_language: str):
    chunks = get_document_chunks(source, thread_id, user_id, project_id, document_id=document_id)
    metadata = chunks[0].metadata
    result = summarize_documents(chunks, target_language=target_language, job_context={
        "user_id": str(metadata.get("user_id") or ""), "thread_id": metadata["thread_id"],
        "project_id": str(metadata.get("project_id") or ""), "document_id": document_id, "model": model,
    })
    if result.status == "completed":
        with mutation_lock:
            complete_document_summary(document_id, result.text, thread_id, user_id, project_id)
    return result
