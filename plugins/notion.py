"""Allowlisted Notion operations, payload validation and presentation."""
import json
import re
from urllib.parse import urlsplit
from uuid import UUID

from jsonschema import Draft202012Validator

from config import N_
from plugins.errors import PluginError
from plugins.results import payload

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


def arguments(name, schema, values):
    if name in READ_TOOLS:
        return read_arguments(name, schema, values["page"] if name == FETCH else values["query"])
    return write_arguments(name, schema, page_id(values["page"]), values["content"], values.get("title", ""))


def preview(name, values):
    return {"title": values.get("title") or ("Create page" if name == CREATE else "Append to page"),
            "fields": [{"label": N_("Page"), "value": values["page"]}, {"label": N_("Content"), "value": values["content"]}]}


def result_url(result, row):
    if row["tool_name"] == APPEND:
        args = row["arguments"].get("data", row["arguments"])
        return "https://www.notion.so/" + page_id(args["page_id"]).replace("-", "")
    data = result.get("structuredContent") or payload(result)
    if not isinstance(data, dict):
        return None
    pages = data.get("pages", [data])
    if isinstance(pages, list) and pages and isinstance(pages[0], dict):
        link = pages[0].get("url") or pages[0].get("id")
        if isinstance(link, str):
            try:
                return "https://www.notion.so/" + page_id(link).replace("-", "")
            except PluginError:
                pass
    return None


def next_page(values, result):
    return None


def present_read(name, records):
    content = records[0]["result"] if records else ""
    text = json.dumps(content, ensure_ascii=False) if not isinstance(content, str) else content
    source = records[0]["request"] if records else {}
    if len(text) > READ_CONTENT_LIMIT:
        return {"source": source, "content": text[:READ_CONTENT_LIMIT], "partial": True,
                "warning": "Only the first 12000 characters were read; this is not the full page."}
    return {"source": source, "content": content, "partial": False}
