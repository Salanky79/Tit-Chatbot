"""  File [celery_app.py] cấu hình cách API gửi công việc và cách worker nhận, chạy công việc đó.
     API và worker cùng import file này, nhưng chạy ở hai process riêng."""

from celery import Celery

import config as cfg

# broker: 	Địa chỉ Redis dùng để chuyển bản tin tác vụ
# backend: 	Địa chỉ Redis dùng để lưu trạng thái và kết quả thực thi Celery
# include: 	Module chứa các tác vụ mà worker cần nạp

# cùng một Redis, dùng hai database logic số 0 và 1.
"""
Một Redis
├── DB 0
│   ├── queue uploads
│   └── queue maintenance
└── DB 1
    └── trạng thái/kết quả tác vụ Celery
"""
celery_app = Celery(
    "tit_uploads", broker=cfg.CELERY_BROKER_URL, backend=cfg.CELERY_RESULT_BACKEND,
    include=["services.documents.upload_tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_default_queue="uploads",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_concurrency=cfg.RAG_UPLOAD_CONCURRENCY, # 1
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=3,
    broker_transport_options={"visibility_timeout": 86400, "socket_timeout": 3,
                              "socket_connect_timeout": 3},
    result_backend_transport_options={"visibility_timeout": 86400},
    redis_socket_connect_timeout=3,
    redis_socket_timeout=3,
    visibility_timeout=86400,
    result_expires=86400,
    task_publish_retry=False,
    
    # khoảng 30 giây, Beat gửi một bản tin "uploads.recover" vào queue maintenance.
    beat_schedule={
        "recover-uploads": {
            "task": "uploads.recover",
            "schedule": cfg.UPLOAD_RECOVERY_SECONDS,
            "options": {"queue": "maintenance", "expires": cfg.UPLOAD_RECOVERY_SECONDS},
        },
    },
)
