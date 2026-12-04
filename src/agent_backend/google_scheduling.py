"""Google Calendar scheduling tools shared by every company.

The same five tools as ``agent_backend.ghl_scheduling`` (``get-available-slots-google``, ``book-appointment-google``,
``find-appointment-google``, ``edit-appointment-google``, ``cancel-appointment-google``) for a calendar that lives in
Google Calendar instead of GoHighLevel. No agent uses them today: they are kept here, ready, so a company that needs
Google only mounts the router with the same hooks it gives the GHL one::

    router = build_google_scheduling_router(hooks)

Google has no list of free slots, so the slots are generated: every start inside the opening windows of the
calendar (``agent_backend.calendar_rules``), from the earliest allowed moment, that does not collide with an existing
event or its buffers.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter

from agent_backend import google_calendar as gcal
from agent_backend.appointment_labels import appointment_labels
from agent_backend.booking_helpers import compute_end_date, format_contact_name, is_future, parse_start_date
from agent_backend.calendar_rules import slot_in_hours, weekday_of
from agent_backend.ghl_scheduling import BookedAppointment, BookingExtras, GhlSchedulingHooks
from agent_backend.scheduling_schemas import (
    AppointmentInfo,
    BookAppointmentRequest,
    BookAppointmentResponse,
    CancelAppointmentRequest,
    CancelAppointmentResponse,
    EditAppointmentRequest,
    EditAppointmentResponse,
    FindAppointmentRequest,
    FindAppointmentResponse,
    Slot,
    SlotsRequest,
    SlotsResponse,
)
from agent_backend.slot_filters import conflicts_with_busy
from agent_backend.slot_summary import summarize_days

logger = logging.getLogger(__name__)

__all__ = ["GOOGLE_TOOL_ROUTES", "build_google_scheduling_router"]

GOOGLE_TOOL_ROUTES = {
    "slots": "/get-available-slots-google",
    "book": "/book-appointment-google",
    "find": "/find-appointment-google",
    "edit": "/edit-appointment-google",
    "cancel": "/cancel-appointment-google",
}
"""The tools of the router, by the short name ``build_google_scheduling_router`` takes in ``tools``."""

_DEFAULT_DURATION = 20


def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def build_google_scheduling_router(hooks: GhlSchedulingHooks, tools: Iterable[str] | None = None) -> APIRouter:
    """Builds the router with the Google Calendar scheduling tools (all five unless ``tools`` says which).

    Args:
        hooks: The company's hooks, the same object ``build_ghl_scheduling_router`` takes. The calendar context
            (``resolve_calendar``) must expose ``key``, ``tool`` (with ``google_client_id``, ``google_client_secret``,
            ``google_refresh_token`` and ``calendar_id``, plus the usual duration, interval, buffer, notice and range
            settings), ``booking`` and ``hours``.
        tools: The tools to expose, among ``slots``, ``book``, ``find``, ``edit`` and ``cancel``; ``None`` exposes all.

    Returns:
        A router; mount it in the plugin's router.

    Raises:
        ValueError: A name in ``tools`` is not one of the five.
    """
    wanted = set(GOOGLE_TOOL_ROUTES) if tools is None else set(tools)
    unknown = wanted - set(GOOGLE_TOOL_ROUTES)
    if unknown:
        raise ValueError(f"Unknown scheduling tools {sorted(unknown)}; choose among {sorted(GOOGLE_TOOL_ROUTES)}")
    router = APIRouter()
    tz = ZoneInfo(hooks.business_tz)

    async def resolve(calendar_type: str | None) -> tuple[Any, Any, str | None, str | None]:
        """Finds the calendar and gets a Google access token: ``(settings, cal, token, error)``."""
        settings = hooks.get_settings()
        cal = hooks.resolve_calendar(settings, calendar_type)
        if cal is None:
            return settings, None, None, hooks.unknown_calendar_message(settings, calendar_type)
        tool = cal.tool
        if not (tool.google_client_id and tool.google_client_secret and tool.google_refresh_token):
            key, p = cal.key, hooks.prefix
            return (
                settings,
                cal,
                None,
                f"Missing {p}_GOOGLE_CLIENT_ID_{key} / {p}_GOOGLE_CLIENT_SECRET_{key} / {p}_GOOGLE_REFRESH_TOKEN_{key} in environment",
            )
        token = await gcal.get_access_token(tool.google_client_id, tool.google_client_secret, tool.google_refresh_token)
        if not token:
            return settings, cal, None, "Failed to obtain Google Calendar access token"
        return settings, cal, token, None

    def earliest_start(now: datetime, tool: Any) -> datetime:
        notice = getattr(tool, "min_notice_minutes", None)
        return now + timedelta(minutes=notice) if notice is not None else hooks.default_earliest(now)

    def candidate_starts(cal: Any, earliest: datetime, days: int, duration: timedelta, step: timedelta):
        """Every start inside the opening windows from ``earliest`` to ``days`` later."""
        first_day = earliest.astimezone(tz).date()
        for offset in range(days + 1):
            day = first_day + timedelta(days=offset)
            noon = datetime(day.year, day.month, day.day, 12, tzinfo=tz)
            for sh, sm, eh, em in cal.hours.window(weekday_of(noon), day.day) or []:
                cursor = datetime(day.year, day.month, day.day, sh, sm, tzinfo=tz)
                close = datetime(day.year, day.month, day.day, eh, em, tzinfo=tz)
                while cursor + duration <= close:
                    if cursor >= earliest and slot_in_hours(cal.hours, cursor, cursor + duration, tz):
                        yield cursor
                    cursor += step

    # ------------------------------------------------------------------ slots
    @router.post("/get-available-slots-google", response_model=SlotsResponse)
    async def get_available_slots_google(req: SlotsRequest):
        user_tz = (req.iana_timezone or "").strip() or hooks.business_tz

        def fail(message: str) -> SlotsResponse:
            return SlotsResponse(success=False, iana_timezone=user_tz, available_slots=[], errors=message)

        try:
            _settings, cal, token, error = await resolve(req.calendar_type)
            if error:
                return fail(error)
            tool = cal.tool
            now = datetime.now(UTC)
            earliest = earliest_start(now, tool)
            duration = timedelta(minutes=tool.duration_minutes)
            step = timedelta(minutes=max(tool.duration_minutes, getattr(tool, "interval_minutes", 0) or 0))
            range_end = earliest + timedelta(days=tool.date_range_days)
            busy = await gcal.get_free_busy(token, tool.calendar_id, earliest - timedelta(days=1), range_end + timedelta(days=1))
            pre = getattr(tool, "pre_buffer_minutes", 0) or 0
            post = getattr(tool, "post_buffer_minutes", 0) or 0
            slots = [
                Slot(start_co=s.isoformat(), start_local=s.astimezone(ZoneInfo(user_tz)).isoformat())
                for s in candidate_starts(cal, earliest, tool.date_range_days, duration, step)
                if not conflicts_with_busy(s, s + duration, busy, pre, post)
            ]
            return SlotsResponse(
                success=True,
                iana_timezone=user_tz,
                available_slots=slots,
                days=summarize_days([slot.start_local for slot in slots], user_tz),
                errors=None,
            )
        except Exception as exc:
            return fail(str(exc))

    # ------------------------------------------------------------------- book
    @router.post("/book-appointment-google", response_model=BookAppointmentResponse)
    async def book_appointment_google(req: BookAppointmentRequest):
        def fail(message: str, reason: str | None = None) -> BookAppointmentResponse:
            return BookAppointmentResponse(success=False, reason=reason, errors=message)

        try:
            settings, cal, token, error = await resolve(req.calendar_type)
            if error:
                return fail(error)
            policy, tool = cal.booking, cal.tool
            try:
                start_dt = parse_start_date(req.start_date)
            except ValueError:
                return fail("start_date is not a valid ISO 8601 date", "invalid_start_date")
            minutes = policy.parse_duration_minutes(req.duration, getattr(tool, "duration_minutes", None) or _DEFAULT_DURATION)
            end_dt = compute_end_date(start_dt, minutes)
            if not is_future(start_dt, datetime.now(UTC)):
                return fail("The date cannot be in the past", "past_date")
            local = start_dt.astimezone(tz)
            if not policy.is_valid_business_hour(weekday_of(local), local.hour, local.minute) or not slot_in_hours(
                cal.hours, start_dt, end_dt, tz
            ):
                return fail("The requested time is outside business hours", "invalid_hour")

            contact_name = format_contact_name(req.contact_name or "")
            contact_email = (req.contact_email or "").strip().lower()
            contact_phone = (req.contact_phone or "").strip()
            if hooks.validate_contact:
                refusal = hooks.validate_contact(req, contact_name, contact_email, contact_phone)
                if refusal:
                    return fail(refusal[1], refusal[0])
            timezone = (req.iana_timezone or "").strip() or hooks.business_tz

            if await gcal.get_free_busy(token, tool.calendar_id, start_dt, end_dt):
                return fail("That time is no longer available", "slot_taken")
            title = (
                hooks.event_title(policy, contact_name, contact_phone)
                if hooks.event_title
                else f"{policy.EVENT_TITLE_PREFIX}{policy.TITLE_SEPARATOR}{contact_name}{policy.TITLE_SEPARATOR}{contact_phone}"
            )
            event = await gcal.create_event(
                access_token=token,
                calendar_id=tool.calendar_id,
                summary=title,
                description=f"Email: {contact_email}\nPhone: {contact_phone}",
                start_dt=start_dt,
                end_dt=end_dt,
                attendee_email=contact_email,
                request_id=f"meet-{start_dt.isoformat()}",
            )
            event_id = event.get("id")
            if not event_id:
                return fail("Failed to create the appointment. The booking was not completed", "creation_failed")

            event_link, meet_link = event.get("htmlLink"), event.get("hangoutLink")
            extras = BookingExtras(event_link=event_link)
            if hooks.after_booking:
                extras = await hooks.after_booking(
                    settings,
                    cal,
                    BookedAppointment(
                        event_id=event_id,
                        meet_link=meet_link,
                        start_dt=start_dt,
                        end_dt=end_dt,
                        contact_name=contact_name,
                        contact_email=contact_email,
                        contact_phone=contact_phone,
                        timezone=timezone,
                        language=req.language,
                        event_link=event_link,
                        provider="google",
                    ),
                )
                extras.event_link = extras.event_link or event_link
            elif hooks.notify_booking:
                extras.errors = await hooks.notify_booking(
                    settings,
                    policy,
                    contact_name=contact_name,
                    contact_phone=contact_phone,
                    start_dt=start_dt,
                    timezone=timezone,
                )
            appointment_date, appointment_time = appointment_labels(start_dt, timezone, req.time_format)
            return BookAppointmentResponse(
                success=True,
                event_id=event_id,
                event_link=extras.event_link,
                calendar_link=extras.calendar_link,
                meet_link=extras.meet_link or meet_link,
                appointment_date=appointment_date,
                appointment_time=appointment_time,
                errors=extras.errors,
            )
        except Exception as exc:
            return fail(str(exc))

    # ------------------------------------------------------------------- find
    @router.post("/find-appointment-google", response_model=FindAppointmentResponse)
    async def find_appointment_google(req: FindAppointmentRequest):
        def fail(message: str) -> FindAppointmentResponse:
            return FindAppointmentResponse(success=False, errors=message)

        name = (req.contact_name or "").strip()
        phone = _digits(req.contact_phone)
        email = (req.contact_email or "").strip().lower()
        if not (name or phone or email):
            return fail("You must provide at least a name, phone, or email to search.")
        if email and ("@" not in email or "." not in email.split("@")[-1]):
            return fail(f"The email '{email}' is not in a valid format.")
        try:
            _settings, cal, token, error = await resolve(req.calendar_type)
            if error:
                return fail(error)
            client_tz = ZoneInfo((req.iana_timezone or hooks.business_tz).strip())
            time_min = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
            events = await gcal.list_events(
                access_token=token, calendar_id=cal.tool.calendar_id, time_min=time_min, time_max=time_min + timedelta(days=36)
            )
            keywords = [w for w in name.lower().split() if len(w) > 2]
            by_phone, by_email, by_name = [], [], []
            for event in events:
                if event.get("status") == "cancelled":
                    continue
                summary, description = event.get("summary", ""), event.get("description", "") or ""
                attendees = [a.get("email", "").lower() for a in event.get("attendees", []) or []]
                text = f"{summary} {description}".lower()
                raw_start = (event.get("start") or {}).get("dateTime") or (event.get("start") or {}).get("date")
                if not raw_start:
                    continue
                start = datetime.fromisoformat(str(raw_start).replace("Z", "+00:00")).astimezone(client_tz)
                info = AppointmentInfo(
                    event_id=event["id"], summary=summary, start_time=hooks.format_start(start), calendar_type=cal.key
                )
                if len(phone) >= 7 and phone in _digits(text):
                    by_phone.append(info)
                elif email and (email in attendees or email in text):
                    by_email.append(info)
                elif keywords and all(k in text for k in keywords):
                    by_name.append(info)
            found = by_phone or by_email or by_name
            if found:
                return FindAppointmentResponse(success=True, appointments=found)
            return fail(f"No appointments found for '{phone or name or email}' in the next month.")
        except Exception as exc:
            return fail(str(exc))

    # ------------------------------------------------------------------- edit
    @router.post("/edit-appointment-google", response_model=EditAppointmentResponse)
    async def edit_appointment_google(req: EditAppointmentRequest):
        def fail(message: str) -> EditAppointmentResponse:
            return EditAppointmentResponse(success=False, errors=message)

        try:
            _settings, cal, token, error = await resolve(req.calendar_type)
            if error:
                return fail(error)
            policy, tool = cal.booking, cal.tool
            start_dt = end_dt = None
            applied_duration = req.new_duration
            if req.new_start_date:
                try:
                    start_dt = parse_start_date(req.new_start_date)
                except ValueError:
                    return fail("new_start_date is not a valid ISO 8601 date")
                if not is_future(start_dt, datetime.now(UTC)):
                    return fail("The new date cannot be in the past")
                local = start_dt.astimezone(tz)
                minutes = policy.parse_duration_minutes(req.new_duration, getattr(tool, "duration_minutes", None) or _DEFAULT_DURATION)
                applied_duration = str(minutes)
                end_dt = compute_end_date(start_dt, minutes)
                if not policy.is_valid_business_hour(weekday_of(local), local.hour, local.minute) or not slot_in_hours(
                    cal.hours, start_dt, end_dt, tz
                ):
                    return fail("The requested new time is outside business hours")
                others = [e for e in await gcal.list_events(token, tool.calendar_id, start_dt, end_dt) if e.get("id") != req.event_id]
                if others:
                    return fail("The requested new time is already taken by another appointment.")
            updated = await gcal.update_event(
                access_token=token, calendar_id=tool.calendar_id, event_id=req.event_id, start_dt=start_dt, end_dt=end_dt
            )
            if not updated:
                return fail("Could not update the event. Please verify the event_id.")
            message, shown = "The appointment has been successfully updated.", None
            if start_dt:
                shown = hooks.format_start(start_dt.astimezone(ZoneInfo((req.iana_timezone or hooks.business_tz).strip())))
                message = f"The appointment has been rescheduled to {shown}."
            return EditAppointmentResponse(success=True, message=message, new_start_time=shown, new_duration=applied_duration)
        except Exception as exc:
            return fail(str(exc))

    # ----------------------------------------------------------------- cancel
    @router.post("/cancel-appointment-google", response_model=CancelAppointmentResponse)
    async def cancel_appointment_google(req: CancelAppointmentRequest):
        try:
            _settings, cal, token, error = await resolve(req.calendar_type)
            if error:
                return CancelAppointmentResponse(success=False, errors=error)
            if await gcal.delete_event(token, cal.tool.calendar_id, req.event_id):
                return CancelAppointmentResponse(success=True, message="The appointment has been successfully canceled.")
            return CancelAppointmentResponse(success=False, errors="Could not delete the event. Please verify the event_id.")
        except Exception as exc:
            return CancelAppointmentResponse(success=False, errors=str(exc))

    kept = {GOOGLE_TOOL_ROUTES[name] for name in wanted}
    router.routes[:] = [route for route in router.routes if getattr(route, "path", None) in kept]
    return router
