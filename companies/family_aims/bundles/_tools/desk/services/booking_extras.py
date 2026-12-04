"""What Family Aims does around a GHL booking, on top of the shared scheduling tools.

``agent_backend.ghl_scheduling`` creates, finds, edits and cancels the appointment. These functions are the hooks
that add what is only Family Aims': the event title, the e-mail check, the link to the Google Calendar event, the
Meet link that appears after the booking, the "add to calendar" link, the internal notice and the confirmation
e-mail to the contact. None of them makes a booking fail once the appointment exists: problems are returned as text.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from agent_backend import date_formatting
from agent_backend.ghl_calendar import get_appointment as ghl_get_appointment
from agent_backend.ghl_calendar import get_meet_link
from agent_backend.ghl_scheduling import BookedAppointment, BookingExtras
from agent_backend.gmail import send_email

from . import booking_engine as engine
from .calendar_links import build_add_to_calendar_link
from .email_templates import render_email_template
from .notifications import join_errors, notify_booking

logger = logging.getLogger(__name__)


def event_title(policy: Any, contact_name: str, contact_phone: str) -> str:
    """Title of the appointment in GHL: ``Family Aims (<tag>) and <name>``."""
    return f"Family Aims ({policy.EVENT_SUMMARY_TAG}) and {contact_name}"


def validate_contact(req: Any, contact_name: str, contact_email: str, contact_phone: str) -> tuple[str, str] | None:
    """Refuses a booking whose e-mail is not usable (the confirmation e-mail goes there).

    Returns:
        ``(reason, message)`` to refuse, or None.
    """
    if not engine.is_valid_email(contact_email):
        return "invalid_email", "The contact email is not valid"
    return None


def _meet_of(event: dict[str, Any]) -> str | None:
    """The video link of a Google Calendar event."""
    if event.get("hangoutLink"):
        return event["hangoutLink"]
    for entry in (event.get("conferenceData") or {}).get("entryPoints", []) or []:
        if entry.get("entryPointType") == "video" and isinstance(entry.get("uri"), str):
            return entry["uri"]
    return None


async def _google_event(
    tool: Any, policy: Any, contact_name: str, start_dt: datetime, end_dt: datetime, meet_link: str | None
) -> dict[str, Any] | None:
    """The Google Calendar event GHL synchronised for the appointment, or None.

    First by its Meet link; if that finds nothing, by time window and title.
    """
    if not (tool.google_client_id and tool.google_client_secret and tool.google_refresh_token and tool.calendar_id):
        return None
    from agent_backend.google_calendar import find_synced_google_event, get_access_token
    from agent_backend.google_calendar import list_events as gcal_list_events

    token = await get_access_token(tool.google_client_id, tool.google_client_secret, tool.google_refresh_token)
    if not token:
        return None
    if meet_link:
        synced = await find_synced_google_event(
            access_token=token,
            calendar_id=tool.calendar_id,
            start_dt=start_dt,
            end_dt=end_dt,
            meet_link=meet_link,
            attempts=4,
        )
        if isinstance(synced, dict) and synced.get("htmlLink"):
            return synced
    events = await gcal_list_events(
        access_token=token,
        calendar_id=tool.calendar_id,
        time_min=start_dt - timedelta(minutes=5),
        time_max=end_dt + timedelta(minutes=5),
    )
    expected = f"family aims ({policy.EVENT_SUMMARY_TAG.lower()}) and"
    candidates = [
        ev
        for ev in events
        if ev.get("status") != "cancelled"
        and expected in (ev.get("summary") or "").lower()
        and contact_name.lower() in (ev.get("summary") or "").lower()
    ]
    exact = []
    for ev in candidates:
        raw = (ev.get("start") or {}).get("dateTime")
        try:
            if isinstance(raw, str) and datetime.fromisoformat(raw.replace("Z", "+00:00")) == start_dt:
                exact.append(ev)
        except ValueError:
            continue
    picked = exact[0] if len(exact) == 1 else (candidates[0] if len(candidates) == 1 else None)
    return picked if isinstance(picked, dict) else None


async def _meet_after_booking(settings: Any, event_id: str) -> str | None:
    """Asks GHL for the Meet link, which can appear in the appointment a few seconds after it is created."""
    try:
        for attempt in range(3):  # ~1+2+4 s at most
            await asyncio.sleep(1 << attempt)
            link = get_meet_link(await ghl_get_appointment(settings.ghl_token, event_id))
            if link:
                return link
    except Exception:
        logger.warning("Could not fetch the Meet link; booking continues without it.", exc_info=True)
    return None


async def after_booking(settings: Any, cal: Any, booked: BookedAppointment) -> BookingExtras:
    """Links, internal notice and confirmation e-mail once the appointment exists."""
    policy, tool = cal.booking, cal.tool
    meet_link, event_link = booked.meet_link, booked.event_link

    if booked.provider == "ghl":  # a Google booking already has its own links
        try:
            event = await _google_event(
                tool, policy, booked.contact_name, booked.start_dt, booked.end_dt, booked.meet_link
            )
            if event:
                event_link = event.get("htmlLink")
                meet_link = meet_link or _meet_of(event)
        except Exception as exc:
            logger.warning("Google Calendar sync lookup failed: %s", exc)

        if not meet_link:
            meet_link = await _meet_after_booking(settings, booked.event_id)

    language = engine.normalize_language(booked.language or "")
    calendar_link = build_add_to_calendar_link(booked.start_dt, booked.end_dt, language, meet_link)
    notify_error = await notify_booking(
        settings,
        calendar=cal.key,
        contact_name=booked.contact_name,
        contact_email=booked.contact_email,
        contact_phone=booked.contact_phone,
        start_dt=booked.start_dt,
        timezone=booked.timezone,
        event_link=event_link,
        meet_link=meet_link,
    )
    extras = BookingExtras(event_link=event_link, calendar_link=calendar_link, meet_link=meet_link, errors=notify_error)
    if policy.EMAIL_TEMPLATE_PREFIX is None:  # this calendar sends no confirmation e-mail
        return extras

    gmail = settings.gmail
    try:
        if not (gmail.google_client_id and gmail.google_client_secret and gmail.google_refresh_token and gmail.sender_email):
            raise RuntimeError(
                "Missing Gmail credentials (FA_GOOGLE_CLIENT_ID_GMAIL / FA_GMAIL_SENDER_EMAIL, etc.) in environment"
            )
        from agent_backend.google_calendar import get_access_token

        token = await get_access_token(gmail.google_client_id, gmail.google_client_secret, gmail.google_refresh_token)
        local_start = booked.start_dt.astimezone(ZoneInfo(booked.timezone))
        html = render_email_template(
            f"{policy.EMAIL_TEMPLATE_PREFIX}_{language.lower()}",
            contact_name=booked.contact_name,
            agent_name=policy.AGENT_NAME,
            booking_date=date_formatting.format_full_date(local_start, language),
            booking_time=date_formatting.format_booking_time(local_start, language),
            meet_link=meet_link or "",
            event_link=event_link or "",
            calendar_link=calendar_link,
        )
        await send_email(token, gmail.sender_email, booked.contact_email, engine.EMAIL_SUBJECTS[language], html)
    except Exception as email_error:
        extras.errors = join_errors(
            f"The appointment was created but email notification failed: {email_error}", notify_error
        )
    return extras
