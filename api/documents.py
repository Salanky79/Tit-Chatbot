from __future__ import annotations

from services.localization.i18n import gettext, get_ui_locale

import config as cfg
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from api.compat import AppValueProxy, app_callable
from api.dependencies import (
    add_image_to_rag,
    create_or_update_conversation,
    get_conversation,
    get_current_user,
    MAX_IMAGE_BYTES,
    SUPPORTED_IMAGE_TYPES,
    _can_access_conversation,
)
from services.images.image_analysis import detect_image_format, read_image_file
from services.documents.rag import discard_document_records, get_image_record
from services.documents.upload_dispatcher import send_upload, wait_upload, QueueUnavailable
from services.documents.mutations import serialized_mutation
from services.documents import upload_jobs
from services.documents.upload_progress import stream_upload
from storage.projects import (
    can_edit_project, delete_project_file_record, get_membership, get_project, register_project_file,
)

router = APIRouter()

get_current_user = app_callable('get_current_user', get_current_user)
get_conversation = app_callable('get_conversation', get_conversation)
create_or_update_conversation = app_callable('create_or_update_conversation', create_or_update_conversation)
add_image_to_rag = app_callable('add_image_to_rag', add_image_to_rag)
logger = AppValueProxy("logger", logging.getLogger("app"))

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


"""
Worker chạy RAG
→ write_progress("extracting")
→ ghi sự kiện vào Redis
→ FastAPI xread() nhận sự kiện
→ yield SSE về trình duyệt
"""

@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    thread_id: str = Form(...),
    is_temporary: str = Form(default="false"),
    project_id: str = Form(default=""),
):
    """Authorize a durable upload and stream worker progress when requested."""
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

        if suffix in cfg.DOCUMENT_EXTENSIONS:
            context = {"user_id": user_id, "thread_id": thread_id, "project_id": project_id,
                       "is_temporary": is_temp_bool, "ui_locale": get_ui_locale()}
            job = await run_in_threadpool(_prepare_document, context, filename, contents, request, bool(conv))
            del contents # API không cần giữ biến chứa byte của file nữa, vì file nguồn đã được lưu xuống ổ đĩa.
            if job.get("result"):
                return JSONResponse(job["result"])
            try:
                # B1: API gửi tác vụ cho worker
                await run_in_threadpool(send_upload, job)

                # B2: API kiểm tra trình duyệt có yêu cầu SSE không
                if "text/event-stream" in str(request.headers.get("accept", "")):

                    # B3: API trả một response dạng luồng
                    return StreamingResponse(stream_upload(job), media_type="text/event-stream",
                                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
                result = await wait_upload(job)
            except QueueUnavailable:
                return JSONResponse({"success": True, "status": "accepted", "document_id": job["document_id"],
                                     "message": gettext("Upload accepted. Send the same file again to retrieve the result.")},
                                    status_code=202)
            return JSONResponse(result)

        result = await run_in_threadpool(_store_image, file_path, contents, filename, file_id,
                                         thread_id, user_id, is_temp_bool, project_id)
        return JSONResponse(result)
    except QueueUnavailable as exc:
        return JSONResponse({"success": False, "message": str(exc)}, status_code=503)
    except PermissionError as exc:
        return JSONResponse({"success": False, "message": str(exc)}, status_code=403)
    except LookupError as exc:
        return JSONResponse({"success": False, "message": str(exc)}, status_code=404)
    except Exception as exc:
        logger.exception("Could not receive upload")
        return JSONResponse({"success": False, "message": str(exc)}, status_code=500)


@serialized_mutation
def _prepare_document(context, filename, contents, request, existed):
    user = get_current_user(request)
    if str(user["id"] if user else "") != str(context["user_id"] or ""):
        raise PermissionError(gettext("You cannot access this conversation."))
    if context["project_id"] and (not get_project(context["project_id"])
                                   or not can_edit_project(context["project_id"], context["user_id"])):
        raise PermissionError(gettext("Project edit permission required to upload files."))
    current = get_conversation(context["thread_id"])
    if existed and not current:
        raise LookupError(gettext("The conversation does not exist."))
    if current and (not _can_access_conversation(current, user)
                    or str(current.get("project_id") or "") != context["project_id"]):
        raise PermissionError(gettext("You cannot access this conversation."))

    # tạo hoặc cập nhật cuộc chat cho upload
    create_or_update_conversation(context["thread_id"], "Uploaded document", user_id=context["user_id"],
                                  is_temporary=context["is_temporary"], project_id=context["project_id"] or None)
    current = get_conversation(context["thread_id"])
    if isinstance(current, dict) and current.get("expires_at"):
        context["expires_at"] = current["expires_at"]

    # Gọi hàm chuẩn bị file và job, rồi trả kết quả
    return upload_jobs.submit_upload(context, filename, contents)


@serialized_mutation
def _store_image(file_path, contents, filename, document_id, thread_id, user_id, temporary, project_id):
    path = Path(file_path)
    upload_jobs.save_file(path, contents)
    try:
        result = add_image_to_rag(file_path, thread_id, filename, user_id=user_id,
                                  document_id=document_id, project_id=project_id or None)
        create_or_update_conversation(thread_id, "Uploaded document", user_id=user_id,
                                      is_temporary=temporary, project_id=project_id or None)
        if project_id:
            register_project_file(project_id, document_id, thread_id, filename, file_path, "image", user_id)
    except Exception:
        # A timed-out RPC may already have written the image. Confirm cleanup first.
        discard_document_records(document_id)
        if project_id:
            delete_project_file_record(project_id, document_id)
        path.unlink(missing_ok=True)
        raise
    return {"success": True, "status": "completed", "document_id": document_id, "source": result["filename"],
            "message": gettext("Uploaded image %(filename)s. You can now ask questions about it.") % {"filename": filename}}
