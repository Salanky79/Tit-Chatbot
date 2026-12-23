from __future__ import annotations

from services.localization.i18n import gettext

import config as cfg
import asyncio
import json
import logging
import os
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from api.compat import AppValueProxy, app_callable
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
from services.documents.rag import RagCleanupError, discard_document_records, publish_document, get_image_record
from services.documents.summary_jobs import delete_summary_jobs
from services.documents import upload_jobs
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

# Keep started uploads alive until commit/rollback, even if the browser disconnects.
_upload_tasks: set[asyncio.Task] = set()
_UPLOAD_HEARTBEAT_SECONDS = 15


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
    """Validate access, then stream upload stages and one terminal result."""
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
            await run_in_threadpool(
                create_or_update_conversation, thread_id, "Uploaded document", user_id=user_id,
                is_temporary=is_temp_bool, project_id=project_id or None,
            )
            conv = await run_in_threadpool(get_conversation, thread_id)
            context = {"user_id": user_id, "thread_id": thread_id, "project_id": project_id,
                       "is_temporary": is_temp_bool}
            if isinstance(conv, dict) and conv.get("expires_at"):
                context["expires_at"] = conv["expires_at"]
            digest = await run_in_threadpool(upload_jobs.content_digest, contents)

            # tìm xem có tồn tại job cũ ko
            job = await run_in_threadpool(upload_jobs.open_upload, context, filename, digest)
            if job["status"] == "completed":
                stream = rag_generator(cached_result=job["result"])
            else:
                # claim_upload => tạo leash (queued or interrupted) => thay đổi status db
                owned = await run_in_threadpool(upload_jobs.claim_upload, job["document_id"], retry=True)
                if owned is None:
                    return JSONResponse({"success": False, "message": gettext(
                        "This file is already being processed. Please wait before uploading it again.")}, status_code=409)
                stream = rag_generator(
                    file_path=job["file_path"], contents=contents, filename=filename,
                    suffix=suffix, file_id=job["document_id"], thread_id=thread_id,
                    user_id=user_id, is_temporary=is_temp_bool, project_id=project_id, job=owned,
                )
            return StreamingResponse(
                stream, media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )

        return StreamingResponse(
            rag_generator(
                file_path=file_path, contents=contents, filename=filename,
                suffix=suffix, file_id=file_id, thread_id=thread_id,
                user_id=user_id, is_temporary=is_temp_bool, project_id=project_id,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    except Exception as exc:
        return JSONResponse({"success": False, "message": str(exc)}, status_code=500)


async def rag_generator(**upload: Any) -> AsyncIterator[str]: # hàm sẽ phát ra các chuỗi bằng yield
    """Bridge the existing blocking pipeline to this request's SSE connection."""
    cached = upload.pop("cached_result", None)
    if cached is not None:
        yield f"data: {json.dumps({'result': cached}, ensure_ascii=False)}\n\n"
        return
    job = upload.pop("job", None)
    events: asyncio.Queue[dict] = asyncio.Queue()
    loop = asyncio.get_running_loop() # lấy event loop đang phục vụ request này
    connected = True # Cho phép/ngừng thêm event khi generator còn hoạt động hoặc đã đóng

    def enqueue(event: dict) -> None:
        if connected:
            events.put_nowait(event) # thêm sự kiện vào queue mà ko cần await

    def write_progress(stage: str) -> None: # đưa tên stage thành event tiến trình
        if job:
            upload_jobs.assert_owner(job)
        try:
            # công việc RAG chạy trong worker thread, còn asyncio.Queue được sử dụng trong event loop.
            # => chuyển báo cáo stage từ worker thread sang event loop bằng call_soon_threadsafe để tránh lỗi.
            loop.call_soon_threadsafe(enqueue, {
                "stage": stage,
                "percent": cfg.RAG_UPLOAD_STAGE_PERCENT[stage],
            })
        except RuntimeError:
            pass  # The server loop may already be closed during shutdown.

    async def process() -> None:
        async def renew_lease() -> None:
            while True:
                await asyncio.sleep(_UPLOAD_HEARTBEAT_SECONDS)
                await run_in_threadpool(upload_jobs.renew_upload, job)

        pulse = asyncio.create_task(renew_lease()) if job else None
        try: # chạy _run_rag_upload trong thread pool để tránh blocking event loop chính
             # khi cần báo bước đang chạy => gọi write_progress để gửi sự kiện về cho client
            result = await run_in_threadpool(
                _run_rag_upload, **upload, on_stage=write_progress, upload_job=job,
            )
            if result.get("status") == "completed":
                result["percent"] = 100
            if job:
                await run_in_threadpool(upload_jobs.finish_upload, job, result)
        except upload_jobs.UploadOwnershipLost:
            result = {"success": False, "status": "error", "message": gettext("Upload failed.")}
        except Exception:
            logger.exception("Could not run upload %s", upload["file_id"])
            result = {"success": False, "status": "error", "message": gettext("Upload failed.")}
        finally:
            if pulse:
                pulse.cancel()
                await asyncio.gather(pulse, return_exceptions=True)
        enqueue({"result": result})

    task = asyncio.create_task(process()) # bắt đầu công việc upload - task
    _upload_tasks.add(task) # cho vào tập hợp _upload_tasks để quản lý các task đang chạy
    task.add_done_callback(_upload_tasks.discard) # khi task hoàn thành, loại bỏ nó khỏi tập hợp _upload_tasks
    try:
        while True:
            try:
                # đọc queue events
                event = await asyncio.wait_for(events.get(), timeout=_UPLOAD_HEARTBEAT_SECONDS)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            # dòng phát sự kiện SSE theo định dạng "data: <json>\n\n"
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if "result" in event:
                break
    finally:
        connected = False


def _run_rag_upload(
    *, file_path: str, contents: bytes, filename: str, suffix: str, file_id: str,
    thread_id: str, user_id: str | None, is_temporary: bool, project_id: str,
    on_stage: Callable[[str], None],
    upload_job: dict | None = None,
) -> dict:
    """Save, index and publish one upload, preserving partial results and rollback."""
    written_to_disk = False
    indexed = False
    registered = False
    try:
        on_stage("saving")
        if upload_job is not None:
            temporary_path = Path(f"{file_path}.{uuid.uuid4().hex}.tmp")
            try:
                with temporary_path.open("wb") as f:
                    f.write(contents)
                    f.flush()
                    os.fsync(f.fileno())
                upload_jobs.assert_owner(upload_job)
                temporary_path.replace(file_path)
                written_to_disk = True
            finally:
                temporary_path.unlink(missing_ok=True)
        else:
            with open(file_path, "wb") as f:
                written_to_disk = True
                f.write(contents)

        if suffix in SUPPORTED_IMAGE_TYPES:
            # Dùng chung UUID của file lưu trên disk để liên kết metadata Chroma với file gốc.
            on_stage("indexing")
            result = add_image_to_rag(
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
                is_temporary=is_temporary, project_id=project_id or None,
            )
            if project_id:
                on_stage("registering")
                register_project_file(project_id, file_id, thread_id, filename, file_path, "image", user_id)
                registered = True
            return {
                "success": True, "status": "completed", "document_id": file_id,
                "source": result["filename"],
                "message": gettext("Uploaded image %(filename)s. You can now ask questions about it.") % {"filename": result["filename"]},
            }

        # An upload job reuses its ID; distinct uploads still have independent chunks.
        # The existing summary job needs the conversation's scope and TTL first.
        if upload_job is None:
            create_or_update_conversation(
                thread_id, "Uploaded document", user_id=user_id,
                is_temporary=is_temporary, project_id=project_id or None,
            )
        result = add_document_to_rag(
            file_path=file_path,
            thread_id=thread_id,
            user_id=user_id,
            document_id=file_id,
            project_id=project_id or None,
            publish=False,
            on_stage=on_stage,
            job_context={
                "user_id": str(user_id or ""), "thread_id": thread_id,
                "project_id": project_id, "document_id": file_id,
            },
            upload_job=upload_job,
        )
        indexed = True
        if project_id:
            if upload_job is not None:
                upload_jobs.assert_owner(upload_job)
            on_stage("registering")
            register_project_file(project_id, file_id, thread_id, filename, file_path, suffix.lstrip("."), user_id)
            registered = True
        if result.get("summary_status", "completed") == "partial":
            return {
                "success": True, "status": "partial", "source": result["filename"],
                "document_id": file_id,
                "message": result["summary_text"] + "\n\n" + gettext(
                    "Request a summary of this file again to continue; you do not need to upload it again."),
            }

        on_stage("publishing")
        if upload_job is not None:
            upload_jobs.assert_owner(upload_job)
        publish_document(file_id)

        return {
            "success": True, "status": "completed",
            "source": result["filename"],
            "document_id": file_id,
            "message": gettext("Uploaded %(filename)s. Chunks created: %(count)s.") % {"filename": result["filename"], "count": result["chunks"]}
        }

    except Exception as e:
        if upload_job is not None:
            if isinstance(e, upload_jobs.UploadOwnershipLost):
                raise
            return {"success": False, "status": "error", "document_id": file_id, "message": str(e)}
        retain_file = isinstance(e, RagCleanupError)
        if indexed:
            try:
                discard_document_records(file_id)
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
        return {"success": False, "status": "error", "document_id": file_id, "message": str(e)}
