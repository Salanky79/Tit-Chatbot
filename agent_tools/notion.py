"""Local tools only prepare previews. The approval API owns remote execution."""
from langchain_core.tools import tool

from plugins.notion import APPEND, CREATE, PluginError
from services.integrations.plugin_actions import draft


def _prepare(tool_name, page, content, title=""):
    try:
        action_id = draft(tool_name, page, content, title)
    except PluginError as exc:
        return str(exc), {}
    return "Draft ready. Ask the user to review and confirm in Plugins → Notion. Nothing has been written yet.", {"notion_draft": action_id}


@tool(response_format="content_and_artifact")
def prepare_notion_page(parent_page: str, title: str, content: str):
    """Prepare one Notion child page. Use the parent page URL or UUID supplied by the user; ask for it if missing. The user reviews the title and Markdown content before writing."""
    return _prepare(CREATE, parent_page, content, title)


@tool(response_format="content_and_artifact")
def prepare_notion_append(page: str, content: str):
    """Prepare Markdown to append at the end of a Notion page. Ask for its page URL or UUID if missing. This prepares a preview and requires confirmation."""
    return _prepare(APPEND, page, content)


TOOLS = {CREATE: prepare_notion_page, APPEND: prepare_notion_append}
