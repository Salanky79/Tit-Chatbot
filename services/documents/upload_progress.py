"""Worker progress in Redis Streams and an authenticated HTTP SSE bridge."""

import asyncio
import json
import logging
from functools import lru_cache
from time import monotonic

import redis
from anyio import CancelScope
from redis import asyncio as async_redis
from starlette.concurrency import run_in_threadpool

import config as cfg
from services.documents import upload_jobs
from services.localization.i18n import gettext

logger = logging.getLogger(__name__)


def progress_key(job: dict) -> str:
    return f"uploads:progress:{job['document_id']}:{job['celery_task_id']}"


@lru_cache(maxsize=1)
def progress_publisher():
    return redis.Redis.from_url(cfg.CELERY_BROKER_URL, decode_responses=True,
                               socket_connect_timeout=2, socket_timeout=2)

"""
Redis — database 0
└── uploads:progress:doc-123:lan-chay-1
    ├── data: {"stage":"extracting","percent":10}
    ├── data: {"stage":"chunking","percent":25}
    └── data: {"stage":"summarizing","percent":30}
"""

# ghi sự kiện vào Redis
def publish_progress(job: dict, event: dict) -> None:
    """Progress delivery is best effort. MongoDB owns the final upload result."""
    try:
        with progress_publisher().pipeline() as pipeline:
            pipeline.xadd(progress_key(job), {"data": json.dumps(event)}, maxlen=64, approximate=False)
            pipeline.expire(progress_key(job), 86400) # có hạn
            pipeline.execute()
    except redis.RedisError:
        logger.warning("Could not publish progress for upload %s", job["document_id"])

# Worker ghi mốc
def report_stage(job: dict, stage: str) -> None:
    publish_progress(job, {"stage": stage, "percent": cfg.RAG_UPLOAD_STAGE_PERCENT[stage]})


def accepted_result(job: dict) -> dict:
    return {"success": True, "status": "accepted", "document_id": job["document_id"],
            "message": gettext("Upload accepted. Send the same file again to retrieve the result.")}


def sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

# B4: Bắt đầu chạy stream_upload(job)
# chạy trong process FastAPI => lấy tiến trình từ Redis và kết quả từ mongoDB để gửi về trình duyệt


async def stream_upload(job: dict):
    # tạo một đối tượng Redis
    client = async_redis.Redis.from_url(cfg.CELERY_BROKER_URL, decode_responses=True,
                                       socket_connect_timeout=2, socket_timeout=3)
    cursor = "0-0" # ghi nhớ đọc đến sự kiện nào
    next_check = 0
    redis_connected = True
    try:
        yield sse({"stage": "queued", "percent": 0})
        while True:
            finished = False
            try:
                # Lấy dữ liệu từ Redis vào FastAPI
                # progress_key(job) tạo tên nơi lưu tiến trình: uploads:progress:doc-123:lan-chay-1
                # sự kiện mới sễ nằm trong biến messages
                messages = await client.xread({progress_key(job): cursor}, block=1000, count=32)
                redis_connected = True
            except redis.RedisError:
                if redis_connected:
                    logger.warning("Upload progress connection interrupted for %s", job["document_id"])
                redis_connected = False
                messages = []
                await asyncio.sleep(1)

            # Đọc từng sự kiện và phát SSE
            for _, entries in messages:
                for cursor, fields in entries:
                    event = json.loads(fields["data"])
                    if event.get("stage") in cfg.RAG_UPLOAD_STAGE_PERCENT:
                        yield sse(event)
                    finished = finished or event.get("finished", False)
            if finished or monotonic() >= next_check:
                current = await run_in_threadpool(upload_jobs.get_upload, job["document_id"])
                if current is None:
                    yield sse({"result": {"success": False, "status": "error",
                                          "document_id": job["document_id"],
                                          "message": gettext("Upload no longer available.")}})
                    return
                if current.get("result"):
                    result = dict(current["result"])
                    if result["status"] == "completed":
                        result["percent"] = 100
                    yield sse({"result": result})
                    return
                if current.get("celery_task_id") != job["celery_task_id"]:
                    yield sse({"result": accepted_result(current)})
                    return
                next_check = monotonic() + 15
                yield ": heartbeat\n\n"
    finally:
        with CancelScope(shield=True):
            await client.aclose()


"""
WORKER                            API

Báo extracting 10% ──→ Redis ──→ xread nhận được
Bắt đầu đọc file                  → yield 10% ra trình duyệt
Đang đọc file...                   → quay lại chờ xread
Đọc xong
Báo chunking 25% ───→ Redis ──→ xread nhận được
Bắt đầu chia chunk                → yield 25% ra trình duyệt

"""
