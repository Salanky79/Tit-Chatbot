"""Google Calendar tools and request preparation for the current sender."""
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from langchain_core.tools import tool

from config import N_
from plugins import google_calendar as remote
from plugins.errors import PluginError
from services.integrations import plugin_actions as actions


PLUGIN_ID = "google_calendar"

# lấy Runtime => kiểm tra kết nối => lấy settings
def _settings():
    return actions.checked_connection(actions.get_runtime(PLUGIN_ID)).get("settings", {})


# chọn và kiểm tra tính hơp lệ của múi giờ, mặc định là múi giờ trong cài đặt người dùng
def _zone_name(value, preferences):
    #value là múi giờ đc llm truyền vào, nếu không có thì lấy múi giờ trong cài đặt người dùng trong preferences
    zone = value or preferences.get("time_zone", "")
    try:
        ZoneInfo(zone) # VD: "Asia/Ho_Chi_Minh", "UTC"
    except (ZoneInfoNotFoundError, ValueError):
        raise PluginError(N_("Choose your calendar and time zone in Plugins first.")) from None
    return zone


"""
settings: object cấu hình lịch gồm:
    calendars: danh sách các lịch lấy từ Google Calendar.
    calendar_ids: các lịch user chọn để đọc.
    write_calendar_id: lịch user chọn để tạo sự kiện.
    time_zone: múi giờ IANA (ví dụ "Asia/Ho_Chi_Minh").
"""
async def _list_events(start_time, end_time, calendar_ids=None, time_zone=None):
    preferences = _settings()
    zone = _zone_name(time_zone, preferences)
    ids = calendar_ids or preferences.get("calendar_ids") or ["primary"]
    return await actions.read(PLUGIN_ID, remote.LIST_EVENTS, [
        {"calendarId": calendar_id, "startTime": start_time, "endTime": end_time,
         "timeZone": zone, "orderBy": "startTime"} for calendar_id in dict.fromkeys(ids)
    ])


# đổi sang tên trường mà tool Goodle nhận
async def _prepare_event(title, start_time, end_time, calendar_id=None, description="", time_zone=None,
                        reminder_minutes=None, reminder_method="popup"):
    preferences = _settings()
    values = {"calendarId": calendar_id or preferences.get("write_calendar_id") or "primary", "summary": title,
              "startTime": start_time, "endTime": end_time, "timeZone": _zone_name(time_zone, preferences)}
    if description:
        values["description"] = description
    if reminder_minutes is not None:
        values.update(useDefaultReminders=False, overrideReminders=[{"method": reminder_method, "minutes": reminder_minutes}])
    else:
        values["useDefaultReminders"] = True
    return await actions.draft(PLUGIN_ID, remote.CREATE, values)


@tool(response_format="content_and_artifact")
def list_google_calendar_events(start_time: str, end_time: str, calendar_ids: list[str] | None = None,
                                time_zone: str | None = None):
    """Read scheduled events in a date/time interval. Times are ISO 8601; use google_calendar_context for today's date, selected calendars and time zone. Calendar IDs default to the user's selected calendars. Returns all result pages."""
    return actions.invoke(_list_events, start_time, end_time, calendar_ids, time_zone)


@tool(response_format="content_and_artifact")
def prepare_google_calendar_event(title: str, start_time: str, end_time: str, calendar_id: str | None = None,
                                  description: str = "", time_zone: str | None = None,
                                  reminder_minutes: int | None = None, reminder_method: str = "popup"):
    """Prepare one timed event for review in Plugins. Requires a title and ISO 8601 start/end; missing or ambiguous details need clarification. Calendar/time zone default to the user's settings. Reminder minutes override calendar defaults; method is popup or email. No event is created until the user approves."""
    return actions.invoke(_prepare_event, title, start_time, end_time, calendar_id, description,
                          time_zone, reminder_minutes, reminder_method)


TOOLS = [list_google_calendar_events, prepare_google_calendar_event]
