"""Authenticated, account-scoped plugin connections and approval cards."""
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, StrictBool

from api.dependencies import get_current_user
from config import N_
from plugins import google_calendar
from plugins.errors import PluginError
from services.integrations import plugin_actions as actions
from services.integrations import plugin_auth as oauth
from services.integrations.providers import PROVIDERS, get_provider
from services.localization.i18n import gettext
from storage import plugins as store
from storage.conversations import get_conversation

router = APIRouter(prefix="/plugins")


def actor(request: Request):
    if "session_id" in request.query_params:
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
def catalog(user_id: str = Depends(actor)):
    result = []
    for provider in PROVIDERS.values():
        try:
            oauth.configuration(provider)
            configured = True
        except PluginError:
            configured = False
        conn = store.connection(user_id, provider.id)
        result.append({"id": provider.id, "name": provider.name, "configured": configured,
                       "authorize_origin": provider.authorize_origin,
                       "status": conn["status"] if conn else "disconnected",
                       "account": conn["account_label"] if conn else "",
                       "settings": conn.get("settings", {}) if conn else {}})
    return {"plugins": result}


@router.get("/actions")
def recent_actions(thread_id: str = "", user_id: str = Depends(actor)):
    conv = get_conversation(thread_id) if thread_id else None
    if conv:
        actions.check_chat(user_id, thread_id, str(conv.get("project_id") or ""))
    elif thread_id:
        return {"actions": actions.recent(user_id, "", "")}
    items = actions.recent(user_id, thread_id, str(conv.get("project_id") or "") if conv else "")
    if thread_id:
        items += actions.recent(user_id, "", "")
    return {"actions": items}


@router.post("/{plugin_id}/connect")
def connect(plugin_id: str, user_id: str = Depends(actor)):
    return {"url": oauth.begin(get_provider(plugin_id), user_id)}


@router.get("/{plugin_id}/callback")
def callback(plugin_id: str, state: str, code: str = "", iss: str = "", user_id: str = Depends(actor)):
    provider = get_provider(plugin_id)
    try:
        # Authorization code đc nhà cung cấp trả về
        oauth.finish(provider, user_id, state, code, iss)
        status = "connected"
    except PluginError:
        status = "failed"
    return RedirectResponse("/?plugin=" + provider.id + "&connection=" + status, status_code=303,
                            headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


@router.delete("/{plugin_id}/connection")
def disconnect(plugin_id: str, user_id: str = Depends(actor)):
    return {"revoked": oauth.disconnect(get_provider(plugin_id), user_id)}


class Decision(BaseModel):
    approve: StrictBool = False
    choice: str | None = None


@router.post("/{plugin_id}/actions/{action_id}/decision")
async def decide(plugin_id: str, action_id: str, body: Decision, user_id: str = Depends(actor)):
    return await actions.decide(user_id, plugin_id, action_id, body.approve, body.choice)


@router.get("/google_calendar/calendars")
async def calendars(approval_id: str | None = None, user_id: str = Depends(actor)):
    conn = store.connection(user_id, "google_calendar")
    if not conn or conn["status"] != "connected":
        raise PluginError(N_("Connect this plugin to use its tools."))
    if approval_id:
        if not ObjectId.is_valid(approval_id):
            raise PluginError(N_("Unknown or expired plugin action."))
        row = store.get_collection("plugin_actions").find_one({"_id": ObjectId(approval_id),
            **store.user_key(user_id, "google_calendar"), "thread_id": "", "tool_name": google_calendar.LIST_CALENDARS,
            "status": "completed", "connection_version": conn["connection_version"], "expires_at": {"$gt": store.now()}})
        if not row:
            raise PluginError(N_("Unknown or expired plugin action."))
        data = json.loads(row["tool_result"])["data"]
    else:
        ctx = actions.Runtime(user_id, "", "", conn["connection_version"], "google_calendar")
        reset = actions.current_runtimes.set({"google_calendar": ctx})
        try:
            content, artifact = await actions.read("google_calendar", google_calendar.LIST_CALENDARS, [{}])
        finally:
            actions.current_runtimes.reset(reset)
        if artifact:
            return {"action_id": artifact["plugin_action"]}
        data = json.loads(content)["data"]
    choices = []
    for page in data["pages"]:
        content = page["result"]
        choices.extend(content.get("data", content).get("calendars", []))
    actions.checked_connection(actions.Runtime(user_id, "", "", conn["connection_version"], "google_calendar"))
    store.get_collection("plugin_connections").update_one({"_id": conn["_id"], "connection_version": conn["connection_version"]},
                                                          {"$set": {"settings.calendars": choices}})
    return {"calendars": choices}


class CalendarSettings(BaseModel):
    calendar_ids: list[str] = Field(min_length=1)
    write_calendar_id: str = Field(min_length=1)
    time_zone: str = Field(min_length=1)


@router.put("/google_calendar/settings")
def save_calendar_settings(body: CalendarSettings, user_id: str = Depends(actor)):
    conn = store.connection(user_id, "google_calendar")
    if not conn or conn["status"] != "connected":
        raise PluginError(N_("Connect this plugin to use its tools."))
    try:
        ZoneInfo(body.time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise PluginError(N_("Use a valid IANA time zone.")) from None
    known = {item["id"] for item in conn.get("settings", {}).get("calendars", [])}
    if not set([*body.calendar_ids, body.write_calendar_id]).issubset(known):
        raise PluginError(N_("Choose calendars from the current account's calendar list."))
    settings = {**conn.get("settings", {}), **body.model_dump()}
    updated = store.get_collection("plugin_connections").update_one(
        {"_id": conn["_id"], "connection_version": conn["connection_version"]}, {"$set": {"settings": settings}})
    if not updated.matched_count:
        raise PluginError(N_("The connection changed. Reopen the plugin."))
    return {"settings": settings}
