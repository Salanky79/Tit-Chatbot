"""Notion search/page reads and write previews for the current sender."""
from langchain_core.tools import tool

from plugins.notion import APPEND, CREATE, FETCH, SEARCH
from services.integrations.plugin_actions import draft, invoke, read


def _prepare(tool_name, page, content, title=""):
    return invoke(draft, "notion", tool_name, {"page": page, "content": content, "title": title})


@tool(response_format="content_and_artifact")
def prepare_notion_page(parent_page: str, title: str, content: str):
    """Prepare one Notion child page under a user-specified or clearly identified parent URL/UUID. Ask if the destination is ambiguous. The user reviews and confirms before writing."""
    return _prepare(CREATE, parent_page, content, title)


@tool(response_format="content_and_artifact")
def prepare_notion_append(page: str, content: str):
    """Prepare Markdown to append to a user-specified or clearly identified page URL/UUID. Ask if the destination is ambiguous. This prepares a preview and requires confirmation."""
    return _prepare(APPEND, page, content)


def _read(tool_name, value):
    return invoke(read, "notion", tool_name, [{"page" if tool_name == FETCH else "query": value}])


@tool(response_format="content_and_artifact")
def search_notion(query: str):
    """Search Notion by keywords. Results are candidate pages, not full page content. Pick the requested page, then use read_notion_page; ask if the intended page is unclear."""
    return _read(SEARCH, query)


@tool(response_format="content_and_artifact")
def read_notion_page(page: str):
    """Read one Notion page URL or UUID. Use its content to answer or summarize; acknowledge any partial-read/truncation notice. A read does not create or change pages."""
    return _read(FETCH, page)


TOOLS = {CREATE: prepare_notion_page, APPEND: prepare_notion_append,
         SEARCH: search_notion, FETCH: read_notion_page}
