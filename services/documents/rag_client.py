"""Typed entry points used by FastAPI and agent tools to reach the local RAG service."""

from __future__ import annotations

from typing import Any

import httpx
from langchain_core.documents import Document

import config as cfg
from services.documents.summarization import SummaryResult
from services.documents.rag_transport import RagUnavailable, service_token
from services.localization.i18n import get_ui_locale


class RagClient:
    def __init__(self, port: int):
        self.base_url = f"http://127.0.0.1:{port}"
        self.timeout = httpx.Timeout(None, connect=3, write=30, pool=5)

    def headers(self) -> dict:
        return {"X-Rag-Token": service_token(), "Accept-Language": get_ui_locale()}

    def call(self, operation: str, parameters: dict):
        try:
            with httpx.Client(trust_env=False, timeout=self.timeout) as client:
                response = client.post(f"{self.base_url}/operations/{operation}",
                                       headers=self.headers(), json=parameters)
        except httpx.RequestError as exc:
            raise RagUnavailable("RAG service unavailable.") from exc
        if response.status_code == 422:
            raise ValueError(response.json()["detail"])
        if response.is_error:
            raise RagUnavailable(f"RAG operation {operation} failed (HTTP {response.status_code}).")
        return response.json()

    async def wait(self, document_id: str) -> dict:
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=self.timeout) as client:
                response = await client.get(f"{self.base_url}/uploads/{document_id}/result",
                                            headers=self.headers())
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RagUnavailable("Upload accepted. Send the same file again to retrieve the result.") from exc
        return response.json()


client = RagClient(cfg.RAG_SERVICE_PORT)


def add_image_to_rag(
    file_path: str,
    thread_id: str,
    filename: str,
    user_id: str | None = None,
    *,
    document_id: str | None = None,
    project_id: str | None = None,
) -> dict:
    return client.call("add_image_to_rag", {
        "file_path": file_path, "thread_id": thread_id, "filename": filename,
        "user_id": user_id, "document_id": document_id, "project_id": project_id,
    })


def get_image_record(
    document_id: str, thread_id: str, user_id: str | None = None,
    project_id: str | None = None, current_chat_only: bool = False,
) -> dict | None:
    return client.call("get_image_record", {
        "document_id": document_id, "thread_id": thread_id, "user_id": user_id,
        "project_id": project_id, "current_chat_only": current_chat_only,
    })


def list_uploaded_images(
    thread_id: str,
    user_id: str | None = None,
    project_id: str | None = None,
    current_chat_only: bool = False,
) -> list[dict]:
    return client.call("list_uploaded_images", {
        "thread_id": thread_id, "user_id": user_id, "project_id": project_id,
        "current_chat_only": current_chat_only,
    })


def list_text_uploads(
    thread_id: str, user_id: str | None = None, project_id: str | None = None,
    current_chat_only: bool = False,
) -> dict[str, str]:
    return client.call("list_text_uploads", {
        "thread_id": thread_id, "user_id": user_id, "project_id": project_id,
        "current_chat_only": current_chat_only,
    })


def resolve_chat_attachments(
    attachments: list[dict[str, str]], thread_id: str,
    user_id: str | None = None, project_id: str | None = None,
) -> list[dict[str, str]]:
    if not attachments:
        return []
    return client.call("resolve_chat_attachments", {
        "attachments": attachments, "thread_id": thread_id, "user_id": user_id,
        "project_id": project_id,
    })


def search_rag(
    query: str, thread_id: str, user_id: str | None = None,
    project_id: str | None = None, current_chat_only: bool = False,
    source: str | None = None, document_id: str | None = None,
    document_ids: list[str] | None = None,
) -> tuple[list[Document], bool]:
    records, cross_thread = client.call("search_rag", {
        "query": query, "thread_id": thread_id, "user_id": user_id,
        "project_id": project_id, "current_chat_only": current_chat_only, "source": source,
        "document_id": document_id, "document_ids": document_ids,
    })
    return [Document(**row) for row in records], cross_thread


def get_document_chunks(
    source: str, thread_id: str, user_id: str | None = None, project_id: str | None = None,
    current_chat_only: bool = False, *, document_id: str | None = None,
) -> list[Document]:
    return [Document(**row) for row in client.call("get_document_chunks", {
        "source": source, "thread_id": thread_id, "user_id": user_id,
        "project_id": project_id, "current_chat_only": current_chat_only,
        "document_id": document_id,
    })]


def complete_document_summary(document_id: str, text: str, thread_id: str,
                              user_id: str | None = None, project_id: str | None = None,
                               current_chat_only: bool = False, *, replace_ready: bool = False) -> None:
    return client.call("complete_document_summary", {
        "document_id": document_id, "text": text, "thread_id": thread_id,
        "user_id": user_id, "project_id": project_id,
        "current_chat_only": current_chat_only, "replace_ready": replace_ready,
    })


def discard_document_records(document_id: str) -> None:
    return client.call("discard_document_records", {"document_id": document_id})


def list_admin_documents() -> list[dict[str, Any]]:
    return client.call("list_admin_documents", {})


def delete_admin_document(document_key: str) -> bool:
    return client.call("delete_admin_document", {"document_key": document_key})


def delete_user_documents(user_id: str) -> dict[str, int]:
    return client.call("delete_user_documents", {"user_id": user_id})


def delete_thread_documents(thread_id: str) -> dict[str, int]:
    return client.call("delete_thread_documents", {"thread_id": thread_id})


def delete_project_documents(project_id: str) -> dict[str, int]:
    return client.call("delete_project_documents", {"project_id": project_id})


def delete_project_document(project_id: str, document_id: str) -> dict[str, int]:
    return client.call("delete_project_document", {"project_id": project_id, "document_id": document_id})


def migrate_thread_documents_to_project(
    thread_id: str,
    project_id: str,
) -> list[dict[str, str]]:
    return client.call("migrate_thread_documents_to_project", {"thread_id": thread_id, "project_id": project_id})


def summarize_upload(source: str, document_id: str, thread_id: str, user_id: str | None,
                     project_id: str | None, model: str, target_language: str) -> SummaryResult:
    return SummaryResult(**client.call("summarize_upload", {
        "source": source, "document_id": document_id, "thread_id": thread_id,
        "user_id": user_id, "project_id": project_id, "model": model,
        "target_language": target_language,
    }))


def search_context(query: str, thread_id: str, user_id: str | None, project_id: str | None,
                   model: str, **filters) -> str:
    return client.call("search_context", {"query": query, "thread_id": thread_id, "user_id": user_id,
                                        "project_id": project_id, "model": model, **filters})
