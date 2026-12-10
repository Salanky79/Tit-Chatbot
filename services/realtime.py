"""Authenticated Socket.IO connections for one application process.

Rooms group connections, not permissions. Mutations still use the HTTP APIs;
notifications tell authenticated browsers to fetch current state.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from typing import Any, Iterable

import socketio
from starlette.concurrency import run_in_threadpool

import config as cfg
from storage.sessions import get_session
from storage.users import get_user_by_id

logger = logging.getLogger(__name__)


@dataclass 
# nhãn dataclass dùng để tạo ra một lớp dữ liệu đơn giản, tự động thêm các phương thức như __init__, __repr__, và __eq__
# dựa trên các trường được định nghĩa trong lớp.
class Connection:
    user_id: str
    session_id: str
    expires_at: datetime
    expiry_timer: asyncio.TimerHandle | None = None # đồng hồ dếm thời gian hết hạn cho kết nối socket


def _identity(session_id: str) -> tuple[str, datetime] | None:
    session = get_session(session_id)
    if not session:
        return None
    user = get_user_by_id(session.get("user_id", ""))
    expires_at = session.get("expires_at")
    if not user or not user.get("is_active", True) or not isinstance(expires_at, datetime):
        return None
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    user_id = str(user.get("id") or user.get("_id") or "")
    return (user_id, expires_at) if user_id and expires_at > datetime.now(timezone.utc) else None


class RealtimeHub:
    """Own socket identities and deadlines; never poll MongoDB for changes."""

    def __init__(self):
        self.sio = socketio.AsyncServer(async_mode="asgi")
        # sever của thư viện Socket.IO được khởi tạo với chế độ async, cho phép xử lý các kết nối không đồng bộ.
        # cho Socket.IO hoạt động theo mô hình async phù hợp với FastAPI/Uvicorn.

        # sid -> Connection
        self.connections: dict[str, Connection] = {}

        # đăng kí callback / truyền hàm vào sio.on()
        self.sio.on("connect", self.connect)
        self.sio.on("disconnect", self.disconnect)

    async def connect(self, sid: str, environ: dict, auth: Any = None):
        # Only the existing HttpOnly cookie establishes identity. Ignore client
        # user IDs, requested rooms, and query-string credentials.
        cookies = SimpleCookie() # giúp tách chuỗi cookie thành các cặp key-value, dễ dàng truy cập và xử lý cookie từ HTTP request.
        try:
            cookies.load(environ.get("HTTP_COOKIE", ""))
            cookie = cookies.get(cfg.SESSION_COOKIE)
            session_id = cookie.value if cookie else ""
            identity = await run_in_threadpool(_identity, session_id) if session_id else None
        except Exception:
            logger.warning("Socket authentication failed", exc_info=True)
            return False # báo socket.io rằng kết nối không được chấp nhận, từ chối kết nối và ngắt kết nối socket.
        if not identity:
            return False
        user_id, expires_at = identity
        connection = Connection(user_id, session_id, expires_at)
        self.connections[sid] = connection
        try:
            await self.sio.enter_room(sid, f"user:{user_id}") # đưa vào room theo user_id

            # tính hạn session
            # lấy event loop đang chạy -> hẹn gọi callback sau delay -> create_task để chạy expire(sid, connection) khi hết thời gian
            delay = max(0, (expires_at - datetime.now(timezone.utc)).total_seconds())
            connection.expiry_timer = asyncio.get_running_loop().call_later(
                delay, lambda: asyncio.create_task(self.expire(sid, connection))
                # Đăng ký công việc expire() với event loop để nó được chạy.
                # self.expire(...) tạo coroutine
                # create_task(coroutine) lên lịch chạy coroutine
                # event loop thực thi expire()
                # create_task chỉ là hàm trigger ko đợi expire() xong
            )
        except Exception:
            self._forget(sid)
            raise
        return True

    def _forget(self, sid: str):
        connection = self.connections.pop(sid, None)
        if connection and connection.expiry_timer:
            connection.expiry_timer.cancel()

    async def disconnect(self, sid: str, reason: Any = None):
        self._forget(sid)

    async def expire(self, sid: str, expected: Connection | None = None):
        if sid not in self.connections or (expected and self.connections[sid] is not expected):
            return
        try:
            # Remove the application subscription before any network operation.
            # A failed disconnect packet must not leave a revoked socket in a
            # user room that will later receive broadcasts.
            await self.sio.leave_room(sid, f"user:{self.connections[sid].user_id}")
            await self.sio.emit("session_expired", {}, to=sid) # gửi riêng tới kết nối đang bị thu hồi chứ ko gửi theo user_id
        except Exception:
            logger.warning("Could not deliver session expiry notification", exc_info=True)
        finally:
            try:
                await self.sio.disconnect(sid)
            except Exception:
                logger.warning("Could not close expired socket", exc_info=True)
            finally:
                await self.sio.manager.disconnect(sid, namespace="/")
                self._forget(sid)

    # User đăng xuất một session
    async def revoke_session(self, session_id: str):
        for sid, connection in list(self.connections.items()):
            if connection.session_id == session_id:
                await self.expire(sid, connection)

    # tài khoản bị khóa / hết hạn / bị xóa
    async def revoke_user(self, user_id: str):
        for sid, connection in list(self.connections.items()):
            if connection.user_id.lower() == str(user_id).lower():
                await self.expire(sid, connection)

    # gửi event sau thao tác project / user / session
    async def emit_to_users(self, event: str, data: dict, user_ids: Iterable[str]):
        for user_id in {str(uid).lower() for uid in user_ids}: # cú pháp tạo set 
            valid = False
            try:
                for sid, connection in list(self.connections.items()):
                    if connection.user_id != user_id:
                        continue
                    # Revalidate on actual activity, never on a polling timer.
                    identity = await run_in_threadpool(_identity, connection.session_id)
                    if self.connections.get(sid) is not connection:
                        continue
                    if not identity or identity[0] != user_id:
                        await self.expire(sid, connection)
                    else:
                        valid = True
                if valid:
                    await self.sio.emit(event, data, to=f"user:{user_id}")
            except Exception:
                logger.warning("Could not deliver realtime notification", exc_info=True)

    async def shutdown(self):
        for sid in list(self.connections):
            self._forget(sid)
        await self.sio.shutdown()


hub = RealtimeHub()
