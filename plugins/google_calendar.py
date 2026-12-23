"""Google Calendar operations, event validation and presentation."""
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jsonschema import Draft202012Validator

from config import N_
from plugins.errors import PluginError
from plugins.results import payload
from services.localization.i18n import gettext

SERVER = "https://calendarmcp.googleapis.com/mcp/v1"
LIST_CALENDARS = "list_calendars"
LIST_EVENTS = "list_events"
CREATE = "create_event"
READ_TOOLS = {LIST_CALENDARS, LIST_EVENTS}
WRITE_TOOLS = {CREATE}
SUPPORTED = READ_TOOLS | WRITE_TOOLS


def arguments(name, schema, values):
    args = dict(values)
    if name in {LIST_EVENTS, CREATE}:
        for key in ("startTime", "endTime"):
            try:
                if "T" not in args[key]: # phải có T ngăn cách ngày và giờ, ví dụ "2024-06-01T10:00:00"
                    raise ValueError
                datetime.fromisoformat(args[key])
            except (KeyError, TypeError, ValueError):
                raise PluginError(N_("Provide a specific start and end date and time.")) from None
        try:
            valid_order = datetime.fromisoformat(args["startTime"]) < datetime.fromisoformat(args["endTime"])
        except TypeError:
            valid_order = False
        if not valid_order:
            raise PluginError(N_("The end time must be after the start time in the same time zone."))
    if args.get("timeZone"):
        try:
            ZoneInfo(args["timeZone"])
        except (ZoneInfoNotFoundError, ValueError):
            raise PluginError(N_("Use a valid IANA time zone.")) from None
    if name == CREATE:
        if not args.get("summary", "").strip():
            raise PluginError(N_("Provide a title for the calendar event."))
        for reminder in args.get("overrideReminders", []): # nhắc trước sự kiện, ví dụ {"method": "popup", "minutes": 10}
            if (reminder.get("method") not in {"popup", "email"} or isinstance(reminder.get("minutes"), bool)
                    or not isinstance(reminder.get("minutes"), int) or reminder["minutes"] < 0):
                raise PluginError(N_("Provide a non-negative reminder time in minutes."))
    if name not in SUPPORTED or not Draft202012Validator(schema).is_valid(args):
        raise PluginError(N_("The provider's tool format changed. Prepare a new request."))
    return args


def preview(name, values):
    reminders = "Calendar defaults"
    if "overrideReminders" in values:
        reminders = "\n".join(gettext("%(minutes)s minutes before (%(method)s)") % {
            "minutes": item["minutes"],
            "method": gettext("Email") if item["method"] == "email" else gettext("Notification"),
        } for item in values["overrideReminders"])
    return {"title": values.get("summary", "Google Calendar"), "fields": [
        {"label": N_("Calendar"), "value": values.get("calendarId", "primary")},
        {"label": N_("Start"), "value": values.get("startTime", "")},
        {"label": N_("End"), "value": values.get("endTime", "")},
        {"label": N_("Time zone"), "value": values.get("timeZone", "")},
        {"label": N_("Description"), "value": values.get("description", "")},
        {"label": N_("Reminders"), "value": reminders},
    ]}


def result_url(result, row):
    data = result.get("structuredContent") or payload(result)
    if not isinstance(data, dict):
        return None
    event = data.get("event", data)
    link = event.get("htmlLink") if isinstance(event, dict) else None
    if isinstance(link, str) and urlsplit(link).scheme == "https" and urlsplit(link).hostname in {"calendar.google.com", "www.google.com"}:
        return link
    return None


def next_page(values, result):
    data = result.get("structuredContent") or payload(result)
    cursor = data.get("nextPageToken") if isinstance(data, dict) else None
    return {**values, "pageToken": cursor} if cursor else None


def present_read(name, records):
    return {"pages": records}


def context(conn):
    preferences = conn.get("settings", {})
    zone = preferences.get("time_zone")
    return {"now_utc": datetime.now(ZoneInfo("UTC")).isoformat(), "time_zone": zone,
            "now_local": datetime.now(ZoneInfo(zone)).isoformat() if zone else None,
            "read_calendar_ids": preferences.get("calendar_ids", []),
            "write_calendar_id": preferences.get("write_calendar_id"),
            "calendars": preferences.get("calendars", [])}
