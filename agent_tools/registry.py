"""Only reviewed local tools are exposed; account data never enters this registry."""
from agent_tools.google_calendar import TOOLS as CALENDAR_TOOLS
from agent_tools.notion import TOOLS as NOTION_TOOLS

PLUGIN_TOOLS = {"notion": tuple(NOTION_TOOLS.values()), "google_calendar": tuple(CALENDAR_TOOLS)}


def get_plugin_tools(plugin_ids):
    return [tool for plugin_id in sorted(set(plugin_ids)) for tool in PLUGIN_TOOLS[plugin_id]]
