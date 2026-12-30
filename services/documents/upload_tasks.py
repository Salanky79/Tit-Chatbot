"""Queue entry points. Business logic lives in ingestion and upload_jobs."""

from celery.exceptions import Ignore

from services.documents import upload_jobs
from services.documents.celery_app import celery_app
from services.documents.ingestion import process_upload
from services.documents.mutations import mutation_lock
from services.documents.upload_dispatcher import recover_uploads
from services.localization.i18n import use_ui_locale



# đăng kí hàm ingest_upload thành một tác vụ Celery với tên uploads.ingest
@celery_app.task(bind=True, name="uploads.ingest", resultrepr_maxsize=0)
def ingest_upload(task, document_id: str) -> dict:
    with mutation_lock():
        job = upload_jobs.claim_upload(document_id, task_id=task.request.id)
    if job is None:
        current = upload_jobs.get_upload(document_id)
        if current and current.get("celery_task_id") == task.request.id and current.get("result"):
            return current["result"]
        # quan trọng khi nhận bản tin trùng: bản tin trùng không được trả một kết quả thành công rỗng trong khi bản tin chính vẫn đang xử lý.
        # a premature SUCCESS into the shared result backend.
        raise Ignore() # là tín hiệu đặc biệt cho Celery: bỏ qua bản tin này, không ghi một kết quả thực thi mới cho nó.
    try:
        with use_ui_locale(job.get("ui_locale")):
            return process_upload(job)
    except upload_jobs.UploadOwnershipLost as exc:
        with mutation_lock():
            try:
                upload_jobs.finish_upload(job, {"success": False, "status": "error",
                                               "document_id": document_id, "message": str(exc)})
            except upload_jobs.UploadOwnershipLost:
                pass
        raise Ignore()


@celery_app.task(name="uploads.recover", ignore_result=True)
def recover_pending_uploads() -> int:
    return recover_uploads()
