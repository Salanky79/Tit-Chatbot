"""Allowlisted Notion MCP operations and Streamable HTTP transport."""
import asyncio
import hashlib
import json
import re
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from uuid import UUID

from config import N_

import httpx
from jsonschema import Draft202012Validator

ORIGIN = "https://mcp.notion.com"
SERVER = ORIGIN + "/mcp"
CREATE = "notion-create-pages"
APPEND = "notion-update-page"
SEARCH = "notion-search"
FETCH = "notion-fetch"
WRITE_TOOLS = {CREATE, APPEND}
READ_TOOLS = {SEARCH, FETCH}
SUPPORTED = WRITE_TOOLS | READ_TOOLS
SEARCH_PAGE_SIZE = 10
READ_CONTENT_LIMIT = 12000


class PluginError(Exception):
    """A user-facing error containing no credentials or raw provider payload."""

    status_code = 400


class AccessDenied(PluginError):
    status_code = 403


def fingerprint(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def page_id(value: str) -> str:
    value = value.strip()
    if "://" in value:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or not any(host == d or host.endswith("." + d) for d in ("notion.so", "notion.site", "notion.com")):
            raise PluginError(N_("Use a Notion page link or page ID."))
        value = parsed.path.rstrip("/").split("/")[-1]
        suffix = re.search(r"(?:^|-)([0-9a-fA-F]{32}|[0-9a-fA-F-]{36})$", value)
        if suffix:
            value = suffix.group(1)
    try:
        return str(UUID(value))
    except ValueError:
        raise PluginError(N_("Use a Notion page link or page ID.")) from None


def write_arguments(name, schema, target, content, title=""):
    """Construct only a single child page or an end insertion. Never accept raw MCP arguments."""
    if not content.strip() or len(content) > 12000:
        raise PluginError(N_("Content must be between 1 and 12000 characters."))
    if name == CREATE and 0 < len(title.strip()) <= 200:
        args = {"parent": {"page_id": target}, "pages": [{"properties": {"title": title}, "content": content}]}
    elif name == APPEND:
        args = {"page_id": target, "command": "insert_content", "content": content, "position": {"type": "end"}}
    else:
        raise PluginError(N_("Unsupported action or invalid page title."))
    variants = [args]
    if name == CREATE:
        variants.append({**args, "parent": {"type": "page_id", "page_id": target}})
    validator = Draft202012Validator(schema)
    for payload in variants:
        candidate = {"data": payload} if "data" in schema.get("properties", {}) else payload
        if validator.is_valid(candidate):
            return candidate
    raise PluginError(N_("Notion changed the tool format. This action is currently unavailable."))

# đọc cấu hình tool Notion từ MCP
def read_arguments(name, schema, value):
    """Build only a keyword search or a page fetch using the discovered schema."""
    wrapped = "data" in schema.get("properties", {})
    payload_schema = schema["properties"]["data"] if wrapped else schema
    if name == SEARCH:
        if not value.strip():
            raise PluginError(N_("Enter keywords to search Notion."))
        args = {"query": value.strip()}
        if "page_size" in payload_schema.get("properties", {}):
            args["page_size"] = SEARCH_PAGE_SIZE
    elif name == FETCH:
        args = {"id": page_id(value)}
    else:
        raise PluginError(N_("Unsupported Notion read tool."))
    candidate = {"data": args} if wrapped else args
    if not Draft202012Validator(schema).is_valid(candidate):
        raise PluginError(N_("Notion changed the tool format. This action is currently unavailable."))
    return candidate


@asynccontextmanager 
# async with notion.session(token) as active => mở sẵn kết nối MCP Notion với token của người dùng,
# trả về active là ClientSession để gọi các tool Notion (đối tượng giao tiếp)
async def session(token):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    local_error = None
    try:
        async with asyncio.timeout(35):
            #Tạo HTTP client, gắn access token vào header / Authorization: Bearer <token>
            async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token}, timeout=20) as client:
                # Thiết lập đường truyền tới: https://mcp.notion.com/mcp
                async with streamable_http_client(SERVER, http_client=client) as (reader, writer, _):
                    async with ClientSession(reader, writer) as active:
                        await active.initialize() # khởi tạo phiên
                        # Let SDK task groups close normally to preserve our own actionable errors.
                        try:
                            yield active # Đưa đối tượng phiên đó ra ngoài qua biến active
                        except PluginError as exc:
                            local_error = exc
    except PluginError:
        raise
    except Exception:
        # SDK transport/task-group errors may contain request details.
        raise PluginError(N_("Notion could not confirm the request. Check your connection and destination page.")) from None
    if local_error:
        raise local_error


async def schemas(active):
    # trả về dict {tool_name: tool_schema} của các tool Notion được MCP hỗ trợ, chỉ lấy các tool trong SUPPORTED
    result = {}
    cursor = None
    for _ in range(20): # tối đa 20 trang tool
        page = await active.list_tools(cursor=cursor)
        result.update({tool.name: tool.inputSchema for tool in page.tools if tool.name in SUPPORTED})
        cursor = page.nextCursor
        if not cursor:
            return result
    raise PluginError(N_("The Notion tool list is too large."))
