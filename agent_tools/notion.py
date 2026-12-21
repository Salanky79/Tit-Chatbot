"""Notion search/page reads and write previews for the current sender."""
import asyncio

from langchain_core.tools import tool

from plugins.notion import APPEND, CREATE, FETCH, SEARCH, PluginError
from services.integrations.plugin_actions import draft, read
from services.localization.i18n import gettext


def _prepare(tool_name, page, content, title=""):
    try:
        action_id = draft(tool_name, page, content, title)
    except PluginError as exc:
        return str(exc), {}
    return "Draft ready. Ask the user to review and confirm in Plugins → Notion. Nothing has been written yet.", {"notion_draft": action_id}


@tool(response_format="content_and_artifact")
def prepare_notion_page(parent_page: str, title: str, content: str):
    """Prepare one Notion child page under a user-specified or clearly identified parent URL/UUID. Ask if the destination is ambiguous. The user reviews and confirms before writing."""
    return _prepare(CREATE, parent_page, content, title)


@tool(response_format="content_and_artifact")
def prepare_notion_append(page: str, content: str):
    """Prepare Markdown to append to a user-specified or clearly identified page URL/UUID. Ask if the destination is ambiguous. This prepares a preview and requires confirmation."""
    return _prepare(APPEND, page, content)


def _read(tool_name, value):
    try:
        return asyncio.run(read(tool_name, value))
    except PluginError as exc:
        return gettext(str(exc))


@tool
def search_notion(query: str):
    """Search Notion by keywords. Results are candidate pages, not full page content. Pick the requested page, then use read_notion_page; ask if the intended page is unclear."""
    return _read(SEARCH, query)


@tool
def read_notion_page(page: str):
    """Read one Notion page URL or UUID. Use its content to answer or summarize; acknowledge any partial-read/truncation notice. A read does not create or change pages."""
    return _read(FETCH, page)


TOOLS = {CREATE: prepare_notion_page, APPEND: prepare_notion_append,
         SEARCH: search_notion, FETCH: read_notion_page}
