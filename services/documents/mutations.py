"""Serialize document mutations across the local API and worker containers."""

import os
from functools import lru_cache, wraps
from pathlib import Path

from filelock import FileLock

import config as cfg

# thân hàm _lock chỉ làm hai việc: chuẩn bị thư mục và trả về đối tượng khóa.
@lru_cache(maxsize=8) # xét cả process_id và path_lock
def _lock(process_id: int, path: str) -> FileLock:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return FileLock(path) # "/app/data/rag-mutation.lock"


def mutation_lock() -> FileLock:
    return _lock(os.getpid(), str(Path(cfg.RAG_MUTATION_LOCK).resolve()))

# decorator
def serialized_mutation(function): # function giữ hàm _prepare_document ban đầu.
    @wraps(function)
    def guarded(*args, **kwargs):
        with mutation_lock(): # chờ đến khi lấy đc khóa
            return function(*args, **kwargs) # mới chạy hàm
    return guarded # return guarded trả về hàm bọc, chưa chạy nó.

"""
Gọi guarded(...)
    ↓
Chờ lấy khóa mutation_lock
    ↓
Chạy nội dung _prepare_document ban đầu
    ↓
Nhả khóa, kể cả khi hàm phát sinh lỗi

"""


