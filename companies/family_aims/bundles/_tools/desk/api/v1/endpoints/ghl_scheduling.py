"""Scheduling tools of Family Aims: GoHighLevel (in use) and Google Calendar (ready, no agent uses it).

The logic is shared by every company (``agent_backend.ghl_scheduling`` and ``agent_backend.google_scheduling``); this
file only says how Family Aims finds its calendars, its default minimum notice and what it does around a booking
(title, e-mail check, links and confirmation e-mail: ``services/booking_extras.py``).
"""

from datetime import datetime

from fastapi import APIRouter

from agent_backend import date_formatting
from agent_backend.ghl_scheduling import GhlSchedulingHooks, build_ghl_scheduling_router
from agent_backend.google_scheduling import build_google_scheduling_router

from ....core.config import BUSINESS_TZ, get_settings
from ....services.booking_extras import after_booking, event_title, validate_contact
from ....services.calendars import resolve_calendar, unknown_calendar_message
from ....services.slot_engine import compute_start_date


def _format_start(moment: datetime) -> str:
    return f"{date_formatting.format_full_date(moment, 'EN')} at {date_formatting.format_booking_time(moment, 'EN')}"


hooks = GhlSchedulingHooks(
    prefix="FA",
    # resolved at call time so tests (and reloads) can replace them
    get_settings=lambda: get_settings(),
    resolve_calendar=lambda settings, calendar_type: resolve_calendar(settings, calendar_type),
    unknown_calendar_message=lambda settings, calendar_type: unknown_calendar_message(settings, calendar_type),
    default_earliest=compute_start_date,
    format_start=_format_start,
    business_tz=BUSINESS_TZ,
    event_title=event_title,
    validate_contact=validate_contact,
    after_booking=after_booking,
)

router = APIRouter()
router.include_router(build_ghl_scheduling_router(hooks))
router.include_router(build_google_scheduling_router(hooks))
