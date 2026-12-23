"""Provider authentication, business adapters and operation deadlines."""
from dataclasses import dataclass
from types import ModuleType

from config import N_
from plugins import google_calendar, notion
from plugins.errors import PluginError
from services.integrations import gg_calendar_auth, notion_auth


@dataclass(frozen=True)
class Provider:
    """Bind OAuth metadata/client/account/revoke hooks to a business adapter."""
    id: str
    name: str
    auth: ModuleType
    remote: ModuleType
    authorize_origin: str
    operation_timeout: float | None = None


PROVIDERS = {
    "notion": Provider("notion", "Notion", notion_auth, notion, notion.ORIGIN, operation_timeout=35),
    "google_calendar": Provider("google_calendar", "Google Calendar", gg_calendar_auth, google_calendar,
                                "https://accounts.google.com"),
}


def get_provider(plugin_id):
    try:
        return PROVIDERS[plugin_id]
    except KeyError:
        raise PluginError(N_("Unknown plugin.")) from None
