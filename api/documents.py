from __future__ import annotations

from services.localization.i18n import gettext

import config as cfg
import asyncio
import json
import logging
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage

from api.compat import AppValueProxy, app_callable, app_value
from api.dependencies import (
    add_document_to_rag,
    add_image_to_rag,
    create_or_update_conversation,
    get_conversation,
    get_current_user,
    MAX_IMAGE_BYTES,
    SUPPORTED_IMAGE_TYPES,
    _can_access_conversation,
)
from services.images.image_analysis import detect_image_format, read_image_file
from services.documents.rag import (
    RagCleanupError, discard_document_records, publish_document, get_image_record,
    write_upload_progress,
)
from services.documents.summary_jobs import delete_summary_jobs
from storage.projects import (
    can_edit_project, delete_project_file_record, get_membership, get_project, register_project_file,
)

router = APIRouter()

get_current_user = app_callable('get_current_user', get_current_user)
get_conversation = app_callable('get_conversation', get_conversation)
create_or_update_conversation = app_callable('create_or_update_conversation', create_or_update_conversation)
add_image_to_rag = app_callable('add_image_to_rag', add_image_to_rag)
add_document_to_rag = app_callable('add_document_to_rag', add_document_to_rag)
logger = AppValueProxy("logger", logging.getLogger("app"))
# Keep uploads alive until commit/rollback even when their HTTP stream disconnects.
_upload_tasks: set[asyncio.Task] = set()


@router.get("/threads/{thread_id}/images/{document_id}")
async def get_image_file(thread_id: str, document_id: str, request: Request, download: bool = False):
    """Serve an image only after checking its owning chat and the current user."""
    user = get_current_user(request)
    if not user:
        return JSONResponse({"error": gettext("Sign in to view this image.")}, status_code=401)
    conversation = get_conversation(thread_id)
    if not conversation or not _can_access_conversation(conversation, user):
        return JSONResponse({"error": gettext("Image not found or access denied.")}, status_code=404)
    # Unowned guest chats do not become accessible through this authenticated media route.
    project_id = str(conversation.get("project_id") or "")
    if not project_id and str(conversation.get("user_id") or "") != str(user["id"]):
        return JSONResponse({"error": gettext("Image not found or access denied.")}, status_code=404)
    image = await run_in_threadpool(get_image_record, document_id, thread_id,
                                    str(user["id"]), project_id or None, True)
    if not image or image.get("thread_id") != thread_id:
        return JSONResponse({"error": gettext("Image not found or access denied.")}, status_code=404)
    try:
        _, mime = await run_in_threadpool(read_image_file, image["file_path"])
    except (ValueError, OSError):
        return JSONResponse({"error": gettext("Image not found or access denied.")}, status_code=404)
    return FileResponse(
        image["file_path"], media_type=mime,
        filename=Path(image["file_path"]).name if download else None,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


# =============================================================================
# 01. Nhận diện định dạng upload
# =============================================================================

def _looks_like_image(contents: bytes, suffix: str) -> bool:
    return suffix.lower() in SUPPORTED_IMAGE_TYPES and detect_image_format(contents) is not None


async def _upload_failure(error: Exception, *, file_path: str | None, file_id: str,
                          suffix: str, project_id: str, indexed: bool,
                          registered: bool, written_to_disk: bool = True) -> JSONResponse:
    retain_file = isinstance(error, RagCleanupError)
    if indexed:
        try:
            await run_in_threadpool(discard_document_records, file_id)
            if suffix in cfg.DOCUMENT_EXTENSIONS:
                delete_summary_jobs({"document_id": file_id})
            if registered:
                delete_project_file_record(project_id, file_id)
        except Exception:
            retain_file = True
            logger.exception("Could not roll back uploaded document %s", file_id)
    if written_to_disk and file_path and not retain_file:
        try:
            Path(file_path).unlink(missing_ok=True)
        except OSError:
            pass
    return JSONResponse({"success": False, "message": str(error)}, status_code=500)


async def _process_document_upload(*, file_path: str, file_id: str, filename: str,
                                   suffix: str, thread_id: str, user_id: str | None,
                                   is_temporary: bool, project_id: str,
                                   writer: Callable[[dict], None] | None = None) -> JSONResponse:
    """Process one document and return its terminal result for the SSE stream."""
    indexed = registered = False
    try:
        # The existing summary job needs the conversation's scope and TTL first.
        create_or_update_conversation(
            thread_id, "Uploaded document", user_id=user_id,
            is_temporary=is_temporary, project_id=project_id or None,
        )
        options = {"writer": writer} if writer is not None else {}
        result = await run_in_threadpool(
            add_document_to_rag, file_path=file_path, thread_id=thread_id,
            user_id=user_id, document_id=file_id, project_id=project_id or None,
            publish=False,
            job_context={"user_id": str(user_id or ""), "thread_id": thread_id,
                         "project_id": project_id, "document_id": file_id},
            **options,
        )
        indexed = True
        write_upload_progress(writer, "finalizing")
        if project_id:
            register_project_file(project_id, file_id, thread_id, filename, file_path, suffix.lstrip("."), user_id)
            registered = True
        if result.get("summary_status", "completed") == "partial":
            return JSONResponse({
                "success": True, "status": "partial", "source": result["filename"],
                "document_id": file_id,
                "message": result["summary_text"] + "\n\n" + gettext(
                    "Request a summary of this file again to continue; you do not need to upload it again."),
            }, status_code=202)
        await run_in_threadpool(publish_document, file_id)
        return JSONResponse({
            "success": True, "source": result["filename"], "document_id": file_id,
            "message": gettext("Uploaded %(filename)s. Chunks created: %(count)s.") % {
                "filename": result["filename"], "count": result["chunks"]},
        })
    except Exception as error:
        return await _upload_failure(error, file_path=file_path, file_id=file_id,
                                     suffix=suffix, project_id=project_id,
                                     indexed=indexed, registered=registered)


def _stream_document_upload(**upload) -> StreamingResponse:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue(maxsize=32)
    connected = True
    terminal = False

    def enqueue(event):
        nonlocal terminal
        if not connected or terminal:
            return
        # A slow client only needs recent progress; terminal events are last.
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(event)
        terminal = "upload_progress" not in event

    def writer(event):
        if connected:
            loop.call_soon_threadsafe(enqueue, {
                "upload_progress": {**event, "document_id": upload["file_id"]},
            })

    async def process():
        try:
            response = await _process_document_upload(**upload, writer=writer)
            result = json.loads(response.body)
        except Exception:
            logger.exception("Could not finish document upload %s", upload["file_id"])
            result = {"success": False, "message": gettext("Upload failed.")}
        event = ("upload_error" if not result["success"] else
                 "upload_partial" if result.get("status") == "partial" else "upload_complete")
        # Preserve ordering with progress scheduled from either thread.
        loop.call_soon(enqueue, {event: {**result, "document_id": upload["file_id"]}})

    # Start before sending headers so even an immediate disconnect cannot strand
    # an accepted file without either publication or rollback.
    task = asyncio.create_task(process())
    _upload_tasks.add(task)
    task.add_done_callback(_upload_tasks.discard)

    async def events():
        nonlocal connected
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), cfg.UPLOAD_PROGRESS_HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                if "upload_progress" not in event:
                    break
        finally:
            # Do not cancel the worker halfway through its writes or rollback.
            connected = False
            while not queue.empty():
                queue.get_nowait()

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "private, no-store", "X-Accel-Buffering": "no",
    })


# =============================================================================
# 02. Upload: kiểm tra quyền, ghi file và lập chỉ mục
# =============================================================================

@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    thread_id: str = Form(...),
    is_temporary: str = Form(default="false"),
    project_id: str = Form(default=""),
):
    """Upload file cá nhân hoặc file dùng chung trong Project."""
    file_path: str | None = None
    file_id = suffix = ""
    written_to_disk = False
    indexed = False
    registered = False
    try:
        filename = Path(file.filename or "uploaded_file").name
        suffix = Path(filename).suffix.lower()

        if suffix not in cfg.DOCUMENT_EXTENSIONS and suffix not in SUPPORTED_IMAGE_TYPES:
            return JSONResponse(
                {
                    "success": False,
                    "message": gettext("Unsupported file type. Upload PDF, DOCX, TXT, MD, PY, CSV, JPG, PNG, or WEBP.")
                },
                status_code=400
            )

        file_id = str(uuid.uuid4())
        safe_filename = filename.replace(" ", "_")
        file_path = f"{cfg.UPLOAD_DIR}/{file_id}_{safe_filename}"
        contents = await file.read()

        if suffix in SUPPORTED_IMAGE_TYPES:
            if len(contents) > MAX_IMAGE_BYTES:
                return JSONResponse(
                    {"success": False, "message": gettext("Image is too large (maximum 14 MB).")},
                    status_code=413,
                )
            detected = detect_image_format(contents)
            if detected is None:
                return JSONResponse(
                    {"success": False, "message": gettext("The uploaded file is not a valid JPG, PNG, or WEBP image.")},
                    status_code=400,
                )
            actual_suffix, _ = detected
            file_path = f"{cfg.UPLOAD_DIR}/{file_id}_{Path(safe_filename).stem}{actual_suffix}"

        user = get_current_user(request)
        user_id = user["id"] if user else None
        is_temp_bool = str(is_temporary).strip().lower() in ("true", "1")
        conv = get_conversation(thread_id)
        project_id = (project_id or "").strip()
        if conv and not _can_access_conversation(conv, user):
            return JSONResponse({"success": False, "message": gettext("You cannot access this conversation.")}, status_code=403)
        if conv and conv.get("project_id"):
            existing_project = str(conv.get("project_id"))
            if project_id and project_id != existing_project:
                return JSONResponse({"success": False, "message": gettext("Conversation belongs to another project.")}, status_code=403)
            project_id = existing_project
        if project_id:
            if not user or not get_project(project_id) or not get_membership(project_id, user_id):
                return JSONResponse({"success": False, "message": gettext("Project not found or access denied.")}, status_code=404)
            if not can_edit_project(project_id, user_id):
                return JSONResponse({"success": False, "message": gettext("Project edit permission required to upload files.")}, status_code=403)
            if conv and str(conv.get("project_id") or "") != project_id:
                return JSONResponse({"success": False, "message": gettext("Conversation is not part of this project.")}, status_code=403)
            if is_temp_bool:
                return JSONResponse({"success": False, "message": gettext("Temporary chats cannot upload project files.")}, status_code=400)
        if not is_temp_bool and conv and conv.get("is_temporary"):
            is_temp_bool = True
        with open(file_path, "wb") as f:
            f.write(contents)
        written_to_disk = True

        if suffix in SUPPORTED_IMAGE_TYPES:
            # Dùng chung UUID của file lưu trên disk để liên kết metadata Chroma với file gốc.
            result = await run_in_threadpool(add_image_to_rag,
                file_path,
                thread_id,
                filename,
                user_id=user_id,
                document_id=file_id,
                project_id=project_id or None,
            )
            indexed = True
            create_or_update_conversation(
                thread_id, "Uploaded document", user_id=user_id,
                is_temporary=is_temp_bool, project_id=project_id or None,
            )
            if project_id:
                register_project_file(project_id, file_id, thread_id, filename, file_path, "image", user_id)
                registered = True
            return JSONResponse({
                "success": True,
                "source": result["filename"],
                "message": gettext("Uploaded image %(filename)s. You can now ask questions about it.") % {"filename": result["filename"]},
            })

        upload = dict(file_path=file_path, file_id=file_id, filename=filename,
                      suffix=suffix, thread_id=thread_id, user_id=user_id,
                      is_temporary=is_temp_bool, project_id=project_id)
        return _stream_document_upload(**upload)

    except Exception as e:
        return await _upload_failure(e, file_path=file_path, file_id=file_id,
                                     suffix=suffix, project_id=project_id,
                                     indexed=indexed, registered=registered,
                                     written_to_disk=written_to_disk)
