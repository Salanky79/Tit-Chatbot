"""Account-bound plugin management for the chat UI."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, StrictBool

from config import N_
from api.dependencies import get_current_user
from plugins.notion import PluginError
from services.integrations import mcp_auth, plugin_actions
from services.localization.i18n import gettext
from storage import plugins as store
from storage.conversations import get_conversation

router = APIRouter(prefix="/plugins")


def actor(request: Request):
    if "session_id" in request.query_params: # chặn các request có session_id trong URL để tránh bị lộ session_id
        raise HTTPException(400, gettext("Use your signed-in session."))
    user = get_current_user(request)
    if not user:
        raise HTTPException(401, gettext("Sign-in required."))
    if request.method not in {"GET", "HEAD"}:
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (origin and origin != str(request.base_url).rstrip("/")):
            raise HTTPException(403, gettext("Invalid request origin."))
    return str(user["id"])


@router.get("")
# chạy hàm actor để lấy user_id, sau đó check xem user_id này đã kết nối với notion chưa, nếu chưa thì trả về status disconnected, nếu đã kết nối thì trả về status connected
def catalog(user_id: str = Depends(actor)): 
    try:
        mcp_auth.configuration()
        configured = True
    except PluginError:
        configured = False
    conn = store.connection(user_id)
    return {"plugins": [{
        "id": store.PLUGIN,
        "configured": configured,
        "status": conn["status"] if conn else "disconnected",
        "account": conn["account_label"] if conn else "",
        "version": conn["connection_version"] if conn else None,
    }]}


@router.post("/notion/connect")
def connect(user_id: str = Depends(actor)):
    return {"url": mcp_auth.begin(user_id)}


@router.get("/notion/callback")
def callback(state: str, code: str = "", iss: str = "", user_id: str = Depends(actor)):
    try:
        mcp_auth.finish(user_id, state, code, iss)
        status = "connected"
    except PluginError:
        status = "failed"
    return RedirectResponse("/?notion=" + status, status_code=303, headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


@router.delete("/notion/connection")
def disconnect(user_id: str = Depends(actor)):
    return {"revoked": mcp_auth.disconnect(user_id)}


def authorized_chat(user_id, thread_id):
    conv = get_conversation(thread_id)
    if conv:
        return plugin_actions.check_chat(user_id, thread_id, str(conv.get("project_id") or ""))
    return None


@router.get("/notion/chats/{thread_id}")
def chat_settings(thread_id: str, user_id: str = Depends(actor)):
    conv = authorized_chat(user_id, thread_id)
    if not conv:
        return {"enabled": False, "new_chat": True, "actions": []}
    conn = store.connection(user_id)
    return {"enabled": store.is_enabled(user_id, thread_id, conn),
            "version": conn["connection_version"] if conn else None,
            "actions": plugin_actions.recent(user_id, thread_id, str(conv.get("project_id") or ""))}


class Selection(BaseModel):
    enabled: StrictBool
    version: str | None = Field(default=None, max_length=64)


@router.put("/notion/chats/{thread_id}")
def select(thread_id: str, body: Selection, user_id: str = Depends(actor)):
    conv = authorized_chat(user_id, thread_id) 
    conn = store.connection(user_id) 
    if body.enabled and (not conn or conn["status"] != "connected" or conn["connection_version"] != body.version):
        raise PluginError(N_("Reconnect your Notion account."))
    if conv:
        store.set_enabled(user_id, conv, conn, body.enabled)
    # For a new chat, persist selection only when chat_stream establishes ownership.
    return {"enabled": body.enabled, "new_chat": conv is None}


class Decision(BaseModel):
    approve: StrictBool


@router.post("/notion/actions/{action_id}/decision")
async def decide(action_id: str, body: Decision, user_id: str = Depends(actor)):
    return await plugin_actions.decide(user_id, action_id, body.approve)
