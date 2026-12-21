"""Account-bound Notion reads and explicitly approved writes."""
import json
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta

from bson import ObjectId
from pymongo import ReturnDocument
from starlette.concurrency import run_in_threadpool

from plugins import notion
from services.integrations import mcp_auth
from storage import plugins as store
from config import N_
from services.localization.i18n import gettext
from storage.conversations import get_conversation
from storage.mongo_client import get_collection
from storage.projects import get_membership
from storage.users import get_user_by_id


@dataclass(frozen=True)
class Runtime:
    user_id: str
    thread_id: str
    project_id: str
    connection_version: str
    schemas: dict


current_runtime: ContextVar[Runtime | None] = ContextVar("notion_runtime", default=None)


def check_chat(user_id, thread_id, project_id):
    """Kiểm tra user còn active, chat khớp project_id và user có quyền truy cập chat/project đó.
    Được gọi ở: checked_connection(), decide() trong file này, api/plugins.py:authorized_chat() và api/chat.py:chat_stream()."""
    user = get_user_by_id(user_id)
    conv = get_conversation(thread_id)
    if not user or not user.get("is_active", True) or not conv or str(conv.get("project_id") or "") != project_id:
        raise notion.AccessDenied(N_("This chat or account is no longer available."))
    if project_id:
        if not get_membership(project_id, user_id):
            raise notion.AccessDenied(N_("Project membership required."))
    elif str(conv.get("user_id") or "") != user_id:
        raise notion.AccessDenied(N_("Chat owner required."))
    return conv


def checked_connection(user_id, thread_id, project_id, version):
    """Xác nhận quyền chat (check_chat), Notion đang được bật cho chat và khớp connection_version.
    Được gọi ở: load_runtime(), draft() và decide() trong file này."""
    check_chat(user_id, thread_id, project_id)
    conn = store.connection(user_id)
    if not store.is_enabled(user_id, thread_id, conn) or conn["connection_version"] != version:
        raise notion.PluginError(N_("Enable your current Notion connection in this chat."))
    return conn


async def load_runtime(user_id, thread_id, project_id, version):
    """Lấy access_token và mở session Notion MCP để lấy inputSchema của các tool hợp lệ, trả về Runtime.
    Được gọi ở: api/chat.py:chat_stream() khi bắt đầu lượt chat có bật Notion."""
    conn = checked_connection(user_id, thread_id, project_id, version)
    token = await run_in_threadpool(mcp_auth.access_token, conn)

    # Mở phiên giao tiếp với Notion bằng token này, rồi dùng biến active để gửi các yêu cầu MCP.
    async with notion.session(token) as active:
        schemas = await notion.schemas(active)
        # → Hỏi danh sách tool và lấy cấu trúc đầu vào của những tool Tit hỗ trợ.
    if not schemas:
        raise notion.PluginError(N_("Your Notion connection offers no supported tools."))
    return Runtime(user_id, thread_id, project_id, version, schemas)


async def read(name, value):
    """Read with the sender's current connection; never create an approval draft."""
    if name not in notion.READ_TOOLS:
        raise notion.PluginError(N_("Unsupported Notion read tool."))
    ctx = current_runtime.get()
    if not ctx or name not in ctx.schemas:
        raise notion.PluginError(N_("Enable your current Notion connection in this chat."))
    conn = checked_connection(ctx.user_id, ctx.thread_id, ctx.project_id, ctx.connection_version)
    args = notion.read_arguments(name, ctx.schemas[name], value)
    token = await run_in_threadpool(mcp_auth.access_token, conn)
    async with notion.session(token) as active:
        checked_connection(ctx.user_id, ctx.thread_id, ctx.project_id, ctx.connection_version)
        result = await active.call_tool(name, args)
    checked_connection(ctx.user_id, ctx.thread_id, ctx.project_id, ctx.connection_version)
    if result.isError:
        raise notion.PluginError(N_("Notion could not read the requested content. Check your access and try again."))
    texts = [block.text for block in result.content if block.type == "text"]
    if result.structuredContent is not None:
        try:
            duplicate = json.loads("\n".join(texts)) == result.structuredContent
        except ValueError:
            duplicate = False
        if not duplicate:
            texts.insert(0, json.dumps(result.structuredContent, ensure_ascii=False))
    content = "\n".join(texts).strip()
    source = ("https://www.notion.so/" + notion.page_id(value).replace("-", "")) if name == notion.FETCH else value.strip()
    if not content:
        content = gettext("Notion returned no content or matching pages.")
    notice = ""
    if len(content) > notion.READ_CONTENT_LIMIT:
        content = content[:notion.READ_CONTENT_LIMIT]
        notice = gettext("Notion content was cut at 12000 characters. This is a partial read; do not claim to have read or summarized the whole page.")
    return json.dumps({"source": source, "notice": notice, "content": content}, ensure_ascii=False)


def draft(name, page, content, title=""):
    """Validate trang đích + tham số tool, băm schema_hash/arguments_hash và lưu draft pending (hạn 24h) vào DB.
    Được gọi ở: agent_tools/notion.py:_prepare() (qua prepare_notion_page và prepare_notion_append)."""
    if name not in notion.WRITE_TOOLS:
        raise notion.PluginError(N_("Unsupported Notion write tool."))
    ctx = current_runtime.get()  # hàm lấy runtime từ ContextVar để xác nhận user/chat/project/connection_version và schemas hợp lệ, nếu không có thì ném lỗi.
    if not ctx or name not in ctx.schemas:
        raise notion.PluginError(N_("Enable your current Notion connection in this chat."))
    conn = checked_connection(ctx.user_id, ctx.thread_id, ctx.project_id, ctx.connection_version)
    target = notion.page_id(page)
    schema = ctx.schemas[name] # lấy schema của từng tool notion theo name
    args = notion.write_arguments(name, schema, target, content, title)
    timestamp = store.now()
    record = {
        **store.user_key(ctx.user_id), "thread_id": ctx.thread_id,
        "project_id": ObjectId(ctx.project_id) if ctx.project_id else None,
        "connection_id": conn["_id"], "connection_version": ctx.connection_version,
        "tool_name": name, "schema_hash": notion.fingerprint(schema),
        "arguments": args, "arguments_hash": notion.fingerprint(args),
        "preview": {"workspace": conn["account_label"], "target": target, "title": title, "content": content},
        "status": "pending", "created_at": timestamp, "expires_at": timestamp + timedelta(hours=24),
    }
    action_id = get_collection("plugin_actions").insert_one(record).inserted_id
    return str(action_id)


def public_action(row):
    """Lọc chỉ giữ các trường an toàn cho UI (id, tool, status, preview, result), ẩn payload/hash nội bộ.
    Được gọi ở: recent() và decide() trong file này."""
    return {"id": str(row["_id"]), "tool": row["tool_name"], "status": row["status"],
            "preview": row["preview"], "result": row.get("result")}


def recent(user_id, thread_id, project_id):
    """Lấy tối đa 20 draft chưa hết hạn gần nhất của cuộc chat hiện tại.
    Được gọi ở: api/plugins.py:chat_settings() (GET /api/plugins/notion/chats/{thread_id})."""
    scope = {"project_id": ObjectId(project_id) if project_id else None}
    rows = get_collection("plugin_actions").find({
        **store.user_key(user_id), **scope, "thread_id": thread_id, "expires_at": {"$gt": store.now()},
    }).sort("created_at", -1).limit(20)
    return [public_action(row) for row in rows]


def result_url(result, row):
    """Tạo URL trang Notion kết quả sau khi chạy xong (dùng target với APPEND, hoặc tách từ metadata của CREATE).
    Được gọi ở: decide() trong file này."""
    target = row["preview"]["target"]
    if row["tool_name"] == notion.APPEND:
        return "https://www.notion.so/" + target.replace("-", "")
    # Only use page metadata, because the user's Markdown can contain unrelated links.
    payloads = [result.structuredContent]
    for block in result.content:
        if block.type == "text":
            try:
                payloads.append(json.loads(block.text))
            except ValueError:
                continue
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        pages = payload.get("pages", [payload])
        if not isinstance(pages, list) or not pages or not isinstance(pages[0], dict):
            continue
        link = pages[0].get("url") or pages[0].get("id")
        if not isinstance(link, str):
            continue
        try:
            page = notion.page_id(link)
        except notion.PluginError:
            continue
        if page != target:
            return "https://www.notion.so/" + page.replace("-", "")
    return None


async def decide(user_id, action_id, approve):
    """Duyệt (approve=True) hoặc hủy (approve=False) draft: kiểm tra hash, claim pending->running và gọi call_tool.
    Được gọi ở: api/plugins.py:decide() (POST /api/plugins/notion/actions/{action_id}/decision)."""
    coll = get_collection("plugin_actions")
    if not ObjectId.is_valid(action_id):
        raise notion.PluginError(N_("Unknown Notion draft."))
    key = {"_id": ObjectId(action_id), **store.user_key(user_id)}
    row = coll.find_one({**key, "expires_at": {"$gt": store.now()}}) #gt lấy các draft chưa hết hạn, nếu hết hạn thì không cho duyệt nữa
    if row is None:
        raise notion.PluginError(N_("Unknown or expired Notion draft."))
    if row["tool_name"] not in notion.WRITE_TOOLS:
        raise notion.PluginError(N_("Unsupported Notion write tool."))
    project_id = str(row["project_id"] or "")
    check_chat(user_id, row["thread_id"], project_id)
    if row["status"] != "pending":
        return public_action(row)
    if not approve:
        updated = coll.find_one_and_update({**key, "status": "pending"}, {"$set": {"status": "cancelled"}},
                                           return_document=ReturnDocument.AFTER) or coll.find_one(key)
        if not updated:
            raise notion.PluginError(N_("Unknown or expired Notion draft."))
        return public_action(updated)
    conn = checked_connection(user_id, row["thread_id"], project_id, row["connection_version"])
    if conn["_id"] != row["connection_id"]:
        raise notion.PluginError(N_("Reconnect your Notion account."))
    token = await run_in_threadpool(mcp_auth.access_token, conn)
    claimed = False
    try:
        # active chính là đối tượng ClientSession của MCP, dùng để gọi call_tool() thực hiện tool Notion với các arguments đã được validate trước đó.
        async with notion.session(token) as active:
            schema = (await notion.schemas(active)).get(row["tool_name"])
        
        # kiểm tra schema và arguments có khớp với hash lưu trong row hay không, nếu không khớp thì ném lỗi, nếu khớp thì gọi call_tool để thực hiện tool
            if not schema or notion.fingerprint(schema) != row["schema_hash"] or notion.fingerprint(row["arguments"]) != row["arguments_hash"]:
                raise notion.PluginError(N_("Tool or draft changed. Prepare a new preview."))
            checked_connection(user_id, row["thread_id"], project_id, row["connection_version"])
            pending = {**key, "status": "pending", "expires_at": {"$gt": store.now()}}
            claimed = coll.update_one(pending, {"$set": {"status": "running"}}).modified_count == 1
        
        # chuyển sang trang thái running để tránh các lượt chat khác cùng thực hiện tool này, nếu đã có lượt chat khác claim trước thì ném lỗi
            if not claimed:
                raise notion.PluginError(N_("This draft has already been handled."))

        # gửi lệnh ghi thật
            result = await active.call_tool(row["tool_name"], row["arguments"])
            if result.isError:
                raise notion.PluginError(N_("Notion reported a tool error."))
            outcome = {"status": "completed", "result": result_url(result, row)}
    except Exception:
        if not claimed:
            raise
        outcome = {"status": "needs_review", "result": None}
    updated = coll.find_one_and_update({"_id": row["_id"], "status": "running"}, {"$set": outcome},
                                       return_document=ReturnDocument.AFTER)
    if updated is None:
        raise notion.PluginError(N_("This draft is no longer available."))
    return public_action(updated)
