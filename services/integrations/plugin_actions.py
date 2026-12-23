"""Request-scoped integrations, guarded reads and explicit write approvals."""
import asyncio
import json
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta

from bson import ObjectId
from jsonschema import Draft202012Validator
from starlette.concurrency import run_in_threadpool

from config import N_
from plugins import mcp_client
from plugins.errors import AccessDenied, PluginError
from plugins.results import fingerprint, payload
from services.integrations import plugin_credentials as credentials
from services.integrations import plugin_auth as oauth
from services.integrations.providers import PROVIDERS, get_provider
from services.localization.i18n import gettext
from storage import plugins as store
from storage.conversations import get_conversation
from storage.mongo_client import get_collection
from storage.projects import get_membership
from storage.users import get_user_by_id



def _approval_fields(result): # form trả lời gg
    request = result.get("inputRequests", {}).get("approval_choice", {}).get("params", {})
    if request.get("mode") != "form" or not result.get("requestState"):
        raise PluginError(N_("The provider returned an unsupported approval form."))
    return {"status": "awaiting_google", "encrypted_request_state": credentials.seal(result["requestState"]),
            "approval": {"message": request.get("message", ""), "schema": request["requestedSchema"]}}



@dataclass(frozen=True)
class Runtime:
    user_id: str
    thread_id: str
    project_id: str
    connection_version: str
    plugin_id: str


current_runtimes: ContextVar[dict[str, Runtime] | None] = ContextVar("plugin_runtimes", default=None)


def check_chat(user_id, thread_id, project_id):
    user = get_user_by_id(user_id)
    if not user or not user.get("is_active", True):
        raise AccessDenied(N_("This chat or account is no longer available."))
    if not thread_id and not project_id:
        return {}
    conv = get_conversation(thread_id)
    if (not conv
            or str(conv.get("project_id") or "") != project_id):
        raise AccessDenied(N_("This chat or account is no longer available."))
    if project_id:
        if not get_membership(project_id, user_id):
            raise AccessDenied(N_("Project membership required."))
    elif str(conv.get("user_id") or "") != user_id:
        raise AccessDenied(N_("Chat owner required."))
    return conv


def checked_connection(ctx):
    check_chat(ctx.user_id, ctx.thread_id, ctx.project_id)
    conn = store.connection(ctx.user_id, ctx.plugin_id)
    if not conn or conn["status"] != "connected" or conn["connection_version"] != ctx.connection_version:
        raise PluginError(N_("The connection changed. Reconnect or prepare a new request."))
    return conn


def load_runtimes(user_id, thread_id, project_id):
    """Offer known local tools without calling an external service."""
    if not user_id:
        return {}
    return {row["plugin_id"]: Runtime(user_id, thread_id, project_id, row["connection_version"], row["plugin_id"])
            for row in store.connected(user_id) if row["plugin_id"] in PROVIDERS}


def get_runtime(plugin_id):
    ctx = (current_runtimes.get() or {}).get(plugin_id)
    if ctx is None:
        raise PluginError(N_("Connect this plugin to use its tools."))
    return ctx


def reference_context():
    references = []
    for plugin_id, ctx in (current_runtimes.get() or {}).items():
        build = getattr(get_provider(plugin_id).remote, "context", None)
        if build:
            references.append((plugin_id + "_context", build(checked_connection(ctx))))
    return references


def public_action(row):
    preview = row["preview"]
    # NOTION: chuyển preview cũ (target/content) sang cấu trúc fields dùng chung.
    if "fields" not in preview:
        preview = {"title": preview.get("title") or "Notion", "fields": [
            {"label": "Page", "value": preview.get("target", "")},
            {"label": "Content", "value": preview.get("content", "")}]}
    fields = []
    for field in preview["fields"]:
        label, value = field["label"], field["value"]
        # GOOGLE CALENDAR: dịch giá trị mô tả lời nhắc mặc định.
        if label == "Reminders" and value == "Calendar defaults":
            value = gettext("Calendar defaults")
        fields.append({"label": gettext(label), "value": value})
    preview = {**preview, "fields": fields}
    return {"id": str(row["_id"]), "plugin": row["plugin_id"], "tool": row["tool_name"],
            "kind": row.get("kind", "write"), "status": row["status"], "preview": preview,
            "result": row.get("result"), "approval": row.get("approval"),
            "can_resume": bool(row.get("tool_result") and row.get("continuation", {}).get("message_id")
                               and not row.get("continuation", {}).get("resumed"))}


def recent(user_id, thread_id, project_id):
    rows = get_collection("plugin_actions").find({
        "user_id": ObjectId(user_id), "thread_id": thread_id,
        "project_id": ObjectId(project_id) if project_id else None, "expires_at": {"$gt": store.now()},
    }).sort("created_at", -1).limit(20)
    return [public_action(row) for row in rows]


def _record(ctx, name, args, schema, preview, kind):
    conv = check_chat(ctx.user_id, ctx.thread_id, ctx.project_id)
    conn = checked_connection(ctx)
    timestamp = store.now()
    expiry = timestamp + timedelta(hours=24)
    if conv.get("expires_at"):
        expiry = min(expiry, conv["expires_at"])
    return {**store.user_key(ctx.user_id, ctx.plugin_id), "thread_id": ctx.thread_id,
            "project_id": ObjectId(ctx.project_id) if ctx.project_id else None,
            "connection_id": conn["_id"], "connection_version": ctx.connection_version,
            "tool_name": name, "arguments": args, "arguments_hash": fingerprint(args), "schema_hash": fingerprint(schema),
            "preview": preview, "kind": kind, "status": "pending", "created_at": timestamp, "expires_at": expiry}


# trả lại dữ liệu cho agent biết 
def _tool_result(data, action=None):
    if action:
        return (gettext("Review the pending request in Plugins."),
                {"plugin_action": str(action["_id"]), "plugin": action["plugin_id"], "status": "pending"})
    return json.dumps({"status": "completed", "data": data}, ensure_ascii=False), {}


async def read(plugin_id, name, requests):
    return await _read_requests(get_runtime(plugin_id), name, [dict(item) for item in requests])


async def _read_requests(ctx, name, requests, records=None, approved_result=None):
    # quyết định sever nào
    provider = get_provider(ctx.plugin_id) 
    if name not in provider.remote.READ_TOOLS:
        raise PluginError(N_("Unsupported read operation."))
    records = list(records or [])
    conn = checked_connection(ctx)

    # quyết định tài khoản nào
    token = await run_in_threadpool(oauth.access_token, provider, conn)
    async with mcp_client.session(provider, token) as active:
        schema = (await mcp_client.schemas(active, provider.remote.SUPPORTED)).get(name)
        if not schema:
            raise PluginError(N_("This tool is not available on the connected account."))
        while requests: # VD: requests = [{"page": "URL_TRANG_NOTION"}]
            values = requests[0]
            args = provider.remote.arguments(name, schema, values)
            checked_connection(ctx)
            result = approved_result if approved_result is not None else await mcp_client.call_tool(active, name, args)
            approved_result = None
            checked_connection(ctx)
            # FORM APPROVAL: lưu yêu cầu theo định dạng Google hiện dùng, chờ user chọn.
            if result.get("resultType") == "input_required":
                row = _record(ctx, name, args, schema, provider.remote.preview(name, values), "read")
                row.update(_approval_fields(result))
                row["read_context"] = {"requests": requests, "records": records}
                row["_id"] = get_collection("plugin_actions").insert_one(row).inserted_id
                return _tool_result(None, row) # báo cáo để duyệt
            if result.get("isError"):
                raise PluginError(N_("The provider could not read the requested content. Check your access."))
            records.append({"request": values, "result": payload(result)})
            requests.pop(0)
            next_values = provider.remote.next_page(values, result)
            if next_values:
                if next_values == values:
                    raise PluginError(N_("The provider returned an invalid page cursor."))
                requests.insert(0, next_values)
    return _tool_result(provider.remote.present_read(name, records))


async def draft(plugin_id, name, values):
    ctx = get_runtime(plugin_id)
    provider = get_provider(plugin_id)
    if name not in provider.remote.WRITE_TOOLS:
        raise PluginError(N_("Unsupported write operation."))
    conn = checked_connection(ctx)
    token = await run_in_threadpool(oauth.access_token, provider, conn)
    async with mcp_client.session(provider, token) as active:
        schema = (await mcp_client.schemas(active, provider.remote.SUPPORTED)).get(name)
        if not schema:
            raise PluginError(N_("This tool is not available on the connected account."))
        args = provider.remote.arguments(name, schema, values)
    row = _record(ctx, name, args, schema, provider.remote.preview(name, values), "write")
    row["_id"] = get_collection("plugin_actions").insert_one(row).inserted_id
    return _tool_result(None, row)


async def decide(user_id, plugin_id, action_id, approve=False, choice=None):
    collection = get_collection("plugin_actions")
    if not ObjectId.is_valid(action_id):
        raise PluginError(N_("Unknown or expired plugin action."))
    key = {"_id": ObjectId(action_id), **store.user_key(user_id, plugin_id)}

    # tìm đúng ID, đúng ng đăng nhập, đúg plugin, chưa hết hạn
    row = collection.find_one({**key, "expires_at": {"$gt": store.now()}})
    if not row:
        raise PluginError(N_("Unknown or expired plugin action."))

    # Kiểm tra quyền và kết nối hiện tại
    ctx = Runtime(user_id, row["thread_id"], str(row["project_id"] or ""), row["connection_version"], plugin_id)
    conn = checked_connection(ctx)
    if conn["_id"] != row["connection_id"]:
        raise PluginError(N_("The connection changed. Reconnect or prepare a new request."))

    # Action còn ở trạng thái được phép xử lý không?
    if row["status"] not in {"pending", "awaiting_google"}:
        return public_action(row)

    # Kiểm tra tool và tham số đã lưu
    provider = get_provider(plugin_id)
    name = row["tool_name"]
    allowed = provider.remote.READ_TOOLS if row.get("kind") == "read" else provider.remote.WRITE_TOOLS
    if name not in allowed or fingerprint(row["arguments"]) != row["arguments_hash"]:
        raise PluginError(N_("The action changed. Prepare a new preview."))

    # XỬ LÝ QUYẾT ĐỊNH USER
    approval = None
    # GOOGLE CALENDAR: gửi lựa chọn của user cùng requestState từ form đã lưu.
    if row["status"] == "awaiting_google":
        if choice is None:
            raise PluginError(N_("Choose an option from the provider's approval form."))
        answer = {"approval_choice": choice}
        if not Draft202012Validator(row["approval"]["schema"]).is_valid(answer):
            raise PluginError(N_("Invalid approval choice."))
        approval = {"requestState": credentials.open_secret(row["encrypted_request_state"]),
                    "inputResponses": {"approval_choice": {"action": "accept", "content": answer}}}
    # DÙNG CHUNG: user hủy bản nháp trước khi gửi thao tác ghi sang MCP.
    elif not approve:
        collection.update_one({**key, "status": "pending"}, {"$set": {"status": "cancelled"}})
        return public_action(collection.find_one(key))
    token = await run_in_threadpool(oauth.access_token, provider, conn)
    claimed = False
    try:
        async with mcp_client.session(provider, token) as active:
            schema = (await mcp_client.schemas(active, provider.remote.SUPPORTED)).get(name)
            if schema is None or fingerprint(schema) != row["schema_hash"]:
                raise PluginError(N_("The action changed. Prepare a new preview."))
            checked_connection(ctx)
            claimed = collection.update_one({**key, "status": row["status"], "expires_at": {"$gt": store.now()}},
                                            {"$set": {"status": "running"}}).modified_count == 1
            if not claimed: # đảm bảo ko bị race condition
                return public_action(collection.find_one(key))
            result = await mcp_client.call_tool(active, name, row["arguments"], approval)

        if result.get("resultType") == "input_required":
            outcome = _approval_fields(result) # form gg trả về yêu cầu người dùng chọn
        elif result.get("isError"):
            outcome = {"status": "cancelled" if choice == "DENY_ONCE" else "error",
                       "result": gettext("The provider declined or could not complete the request.")}
        # DÙNG CHUNG: tiếp tục lượt đọc còn dở sau khi đã được nhà cung cấp duyệt.
        elif row.get("kind") == "read":
            checked_connection(ctx)
            data = row["read_context"]

            content, artifact = await _read_requests(ctx, name, data["requests"], data["records"], result)
            if artifact:
                following = {"_id": ObjectId(artifact["plugin_action"])}
                collection.update_one(following, {"$set": {"continuation": row.get("continuation", {})}})
                outcome = {"status": "cancelled", "result": gettext("Another provider approval is required.")}
            else:
                outcome = {"status": "completed", "tool_result": content}
        else:
            outcome = {"status": "completed", "result": provider.remote.result_url(result, row)}
    except Exception:
        if not claimed:
            raise
        outcome = {"status": "needs_review", "result": gettext("The result could not be confirmed. Check the destination before trying again.")}
    # DÙNG CHUNG: lưu trạng thái/kết quả của action sau khi xử lý.
    collection.update_one({**key, "status": "running"}, {"$set": outcome})
    return public_action(collection.find_one(key))


def bind_continuation(action_id, user_id, thread_id, message, model):
    get_collection("plugin_actions").update_one({"_id": ObjectId(action_id), "user_id": ObjectId(user_id),
                                               "thread_id": thread_id}, {"$set": {"continuation": {
        "message_id": message.id, "tool_call_id": message.tool_call_id, "model": model, "resumed": False,
    }}})


def invoke(operation, *args):
    """One sync/async bridge for ToolNode's synchronous streaming path."""
    try:
        return asyncio.run(operation(*args))
    except PluginError as exc:
        return gettext(str(exc)), {}
