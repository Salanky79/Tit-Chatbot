"""Run with python rag_service.py, separately from app.py."""

import secrets
from contextlib import asynccontextmanager, nullcontext

import uvicorn
from fastapi import Body, Depends, FastAPI, Header, HTTPException

import config as cfg
from services.documents import rag
from services.documents.rag_transport import service_token
from services.documents.upload_worker import UploadWorker
from services.localization.i18n import LocaleMiddleware


def authenticate(x_rag_token: str = Header(default="")):
    if not secrets.compare_digest(x_rag_token.encode(), service_token().encode()):
        raise HTTPException(403, "Internal service authentication required.")


# Explicit allowlist. HTTP callers cannot select arbitrary Python functions.
OPERATIONS = {func.__name__: func for func in (
    rag.resolve_chat_attachments, rag.search_rag, rag.search_context, rag.summarize_upload,
    rag.get_document_chunks, rag.list_text_uploads, rag.list_uploaded_images,
    rag.get_image_record, rag.list_admin_documents,
)}
SERIALIZED_WRITES = {func.__name__: func for func in (
    rag.add_image_to_rag, rag.discard_document_records, rag.complete_document_summary,
    rag.delete_user_documents, rag.delete_thread_documents, rag.delete_project_documents,
    rag.delete_project_document, rag.delete_admin_document, rag.migrate_thread_documents_to_project,
)}


def create_app(worker: UploadWorker):
    @asynccontextmanager
    async def lifespan(app):
        await worker.start()
        try:
            yield
        finally:
            await worker.stop()

    service = FastAPI(lifespan=lifespan, dependencies=[Depends(authenticate)],
                      docs_url=None, redoc_url=None, openapi_url=None)
    service.add_middleware(LocaleMiddleware)

    @service.get("/uploads/{document_id}/result")
    async def result(document_id: str):
        return await worker.result(document_id)

    @service.post("/operations/{operation}")
    def run(operation: str, parameters: dict = Body(...)):
        handler = SERIALIZED_WRITES.get(operation) or OPERATIONS.get(operation)
        if handler is None:
            raise HTTPException(404, "Unknown RAG operation.")
        try:
            with rag.mutation_lock if operation in SERIALIZED_WRITES else nullcontext():
                return handler(**parameters)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    return service


app = create_app(UploadWorker(cfg.RAG_UPLOAD_CONCURRENCY))

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=cfg.RAG_SERVICE_PORT)
