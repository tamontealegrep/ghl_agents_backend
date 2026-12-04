"""GoHighLevel availability tool of Family Aims.

The logic is shared by every company (``agent_backend.ghl_scheduling``); this file only says how Family Aims
finds its calendars, its default minimum notice and its opening hours. Booking, rescheduling, finding and
cancelling keep their own endpoints in this plugin (they send the client e-mails, links and languages).
"""

from datetime import datetime
from types import SimpleNamespace

from agent_backend import date_formatting
from agent_backend.ghl_scheduling import GhlSchedulingHooks, build_ghl_scheduling_router

from ....core.config import BUSINESS_TZ, get_settings
from ....services.calendars import CalendarHours, resolve_calendar, unknown_calendar_message
from ....services.slot_engine import compute_start_date


def _resolve_calendar(settings, calendar_type):
    """The calendar in the shape the shared module reads: key, settings, booking rules and opening hours."""
    cal = resolve_calendar(settings, calendar_type)
    if cal is None:
        return None
    return SimpleNamespace(key=cal.key, tool=cal.tool, booking=cal.booking, hours=CalendarHours(cal.slots))


def _format_start(moment: datetime) -> str:
    return f"{date_formatting.format_full_date(moment, 'EN')} at {date_formatting.format_booking_time(moment, 'EN')}"


router = build_ghl_scheduling_router(
    GhlSchedulingHooks(
        prefix="FA",
        # resolved at call time so tests (and reloads) can replace them
        get_settings=lambda: get_settings(),
        resolve_calendar=_resolve_calendar,
        unknown_calendar_message=lambda settings, calendar_type: unknown_calendar_message(settings, calendar_type),
        default_earliest=compute_start_date,
        format_start=_format_start,
        business_tz=BUSINESS_TZ,
    ),
    tools=("slots",),
)
