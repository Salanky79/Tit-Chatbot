"""Process one owned upload using the existing RAG and summary checkpoints."""

import logging
import threading
from contextlib import contextmanager
from pathlib import Path

from services.documents import rag, upload_jobs, upload_progress
from services.documents.mutations import mutation_lock
from services.localization.i18n import gettext
from storage.conversations import get_conversation
from storage.projects import register_project_file

logger = logging.getLogger(__name__)


def assert_upload_scope(job: dict) -> None:
    upload_jobs.assert_owner(job)
    conversation = get_conversation(job["thread_id"])
    if (not conversation or str(conversation.get("project_id") or "") != job["project_id"]
            or (not job["project_id"] and str(conversation.get("user_id") or "") != job["user_id"])):
        raise upload_jobs.UploadOwnershipLost("The conversation was deleted or moved.")


@contextmanager
def keep_upload_alive(job: dict):
    stopped = threading.Event() # một tín hiệu để yêu cầu dừng.

    def heartbeat():
        while not stopped.wait(upload_jobs.LEASE_SECONDS / 3): # Chờ tối đa 30 giây. Nếu chưa nhận tín hiệu dừng thì chạy phần bên trong, rồi lặp lại.
            try:
                upload_jobs.renew_upload(job) # Cập nhật thời hạn quyền xử lý trong MongoDB.
            except Exception:
                logger.exception("Lost upload lease for %s", job["document_id"])
                return

    # tạo một thread để chạy heartbeat
    # daemon=True: thread phụ không giữ process sống nếu process cần thoát.

    pulse = threading.Thread(target=heartbeat, daemon=True, name="upload-lease")
    pulse.start()
    try:
        yield
    finally:
        stopped.set()
        pulse.join(timeout=1)


def process_upload(job: dict) -> dict:
    document_id = job["document_id"]
    translate = lambda message: gettext(message, locale=job.get("ui_locale"))

    # Trong process đang thực thi tác vụ, có hai luồng: luồng xử lý RAG / Thread pulse (định kỳ ra hạn xử lý)
    # định kỳ 30 giây cập nhật MongoDB: “Worker vẫn đang làm; kéo dài quyền xử lý thêm 90 giây kể từ hiện tại.”
    with keep_upload_alive(job):
        try:
            with mutation_lock():
                assert_upload_scope(job)

            # kiểm tra job và file
            path = Path(job["file_path"])
            if not path.is_file() or upload_jobs.file_digest(path) != job["content_sha256"]:
                raise ValueError("Source missing or changed. Send the file again.")
            
            # chạy RAG
            result = rag.add_document_to_rag(
                file_path=str(path), thread_id=job["thread_id"], user_id=job["user_id"] or None,
                document_id=document_id, project_id=job["project_id"] or None,
                publish=False, upload_job=job,
                on_stage=lambda stage: upload_progress.report_stage(job, stage),
                job_context={key: job[key] for key in ("user_id", "thread_id", "project_id", "document_id")},
            )

            # Hoàn tất việc đưa tài liệu vào sử dụng
            status = result.get("summary_status", "completed")
            with mutation_lock():
                assert_upload_scope(job)
                if job["project_id"]:
                    # check xem có project_id ko
                    upload_progress.report_stage(job, "registering")
                    register_project_file(job["project_id"], document_id, job["thread_id"], job["filename"],
                                          str(path), path.suffix.lstrip("."), job["user_id"])
                
                # nếu là partial thì chưa công bố
                if status == "partial":
                    message = result["summary_text"] + "\n\n" + translate(
                        "Request a summary of this file again to continue; you do not need to upload it again.")
                
                # Lưu kết quả và báo kết thúc
                else:
                    upload_progress.report_stage(job, "publishing")
                    # Công bố tài liệu sẵn sàng sử dụng. Đây là lý do lúc trước truyền publish=False: để worker hoàn tất các bước liên quan rồi mới công bố.
                    rag.publish_document(document_id)
                    message = translate("Uploaded %(filename)s. Chunks created: %(count)s.") % {
                        "filename": result["filename"], "count": result["chunks"]}
                response = {"success": True, "status": status, "document_id": document_id,
                            "source": result["filename"], "message": message}

                # lưu kết quả cuối vào MongoDB job_reloading, cập nhật trạng thái và bỏ quyền xử lý/lease của worker.
                upload_jobs.finish_upload(job, response)

                # Ghi tín hiệu kết thúc vào Redis. 
                # FastAPI đọc được tín hiệu này sẽ lấy kết quả từ MongoDB và gửi sự kiện kết quả cuối cho trình duyệt.
                upload_progress.publish_progress(job, {"finished": True})
                return response
        except upload_jobs.UploadOwnershipLost:
            raise
        except Exception as exc:
            logger.exception("Could not process upload %s", document_id)
            response = {"success": False, "status": "error", "document_id": document_id,
                        "message": str(exc)}
            with mutation_lock():
                upload_jobs.finish_upload(job, response)
                upload_progress.publish_progress(job, {"finished": True})
            return response
