"""The shared Google Calendar scheduling tools, with a fake company and a fake Google."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_backend import google_calendar
from agent_backend.calendar_rules import ConfiguredHours
from agent_backend.ghl_scheduling import GhlSchedulingHooks
from agent_backend.google_scheduling import build_google_scheduling_router

BOGOTA = ZoneInfo("America/Bogota")


class Booking:
    EVENT_TITLE_PREFIX = "Visit"
    TITLE_SEPARATOR = " - "

    @staticmethod
    def parse_duration_minutes(raw, default=20):
        return int(raw) if raw and str(raw).isdigit() else default

    @staticmethod
    def is_valid_business_hour(weekday, hour, minute):
        return 1 <= weekday <= 5


def monday():
    day = datetime.now(BOGOTA).date() + timedelta(days=3)
    while day.isoweekday() != 1:
        day += timedelta(days=1)
    return day


def at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=BOGOTA)


@pytest.fixture
def world(monkeypatch):
    tool = SimpleNamespace(
        google_client_id="id",
        google_client_secret="secret",
        google_refresh_token="refresh",
        calendar_id="cal@group",
        duration_minutes=30,
        interval_minutes=0,
        pre_buffer_minutes=0,
        post_buffer_minutes=0,
        min_notice_minutes=0,
        date_range_days=7,
    )
    # two windows: the gap between them is the lunch break
    hours = ConfiguredHours("FT", {"hours": {d: [[8, 0, 12, 0], [14, 0, 17, 0]] for d in range(1, 6)}})
    settings = SimpleNamespace(calendars={"FT": tool})
    cal = SimpleNamespace(key="FT", tool=tool, booking=Booking, hours=hours)
    hooks = GhlSchedulingHooks(
        prefix="XX",
        get_settings=lambda: settings,
        resolve_calendar=lambda s, ct: cal if (ct or "").upper() == "FT" else None,
        unknown_calendar_message=lambda s, ct: f"Unknown calendar_type '{ct}'",
        default_earliest=lambda now: now,
    )
    app = FastAPI()
    app.include_router(build_google_scheduling_router(hooks))
    w = SimpleNamespace(client=TestClient(app), tool=tool, busy=[], events=[], created={}, deleted=[], updated={})

    async def token(*args):
        return "tok"

    async def free_busy(token, calendar_id, start, end):
        return w.busy

    async def create_event(**kwargs):
        w.created = kwargs
        return {"id": "evt1", "htmlLink": "https://cal/evt1", "hangoutLink": "https://meet/x"}

    async def list_events(*args, **kwargs):
        return w.events

    async def delete_event(token, calendar_id, event_id):
        w.deleted.append(event_id)
        return True

    async def update_event(**kwargs):
        w.updated = kwargs
        return {"id": kwargs["event_id"]}

    monkeypatch.setattr(google_calendar, "get_access_token", token)
    monkeypatch.setattr(google_calendar, "get_free_busy", free_busy)
    monkeypatch.setattr(google_calendar, "create_event", create_event)
    monkeypatch.setattr(google_calendar, "list_events", list_events)
    monkeypatch.setattr(google_calendar, "delete_event", delete_event)
    monkeypatch.setattr(google_calendar, "update_event", update_event)
    return w


def test_unknown_tools_are_rejected():
    """Asking for a tool the module does not have fails when the router is built."""
    with pytest.raises(ValueError):
        build_google_scheduling_router(SimpleNamespace(business_tz="America/Bogota"), tools=["nope"])


def test_slots_follow_the_windows_and_skip_busy_times(world):
    """Slots are generated inside the windows (none in the gap) and skip existing events and their buffers."""
    day = monday()
    world.tool.date_range_days = 10
    world.tool.post_buffer_minutes = 10
    world.busy = [(at(day, 9).astimezone(UTC), at(day, 9, 30).astimezone(UTC))]

    body = world.client.post("/get-available-slots-google", json={"calendar_type": "FT"}).json()

    assert body["success"] is True
    starts = [s["start_co"][11:16] for s in body["available_slots"] if s["start_co"][:10] == day.isoformat()]
    assert starts[:3] == ["08:00", "08:30", "10:00"]  # 09:00 is busy and 09:30 is inside the 10 min after it
    assert "11:30" in starts and "12:00" not in starts and "13:30" not in starts and "14:00" in starts
    assert "16:30" in starts and "17:00" not in starts


def test_calendar_type_is_required(world):
    """Without calendar_type every tool answers with an error."""
    body = world.client.post("/get-available-slots-google", json={}).json()
    assert body["success"] is False and "calendar_type" in body["errors"]


def test_missing_credentials_name_the_variables(world):
    """A calendar without Google credentials names the variables to set."""
    world.tool.google_refresh_token = ""
    body = world.client.post("/get-available-slots-google", json={"calendar_type": "FT"}).json()
    assert "XX_GOOGLE_REFRESH_TOKEN_FT" in body["errors"]


def test_book_creates_the_event(world):
    """A booking inside a window creates the event with the title and returns its links."""
    start = at(monday(), 9)
    body = world.client.post(
        "/book-appointment-google",
        json={
            "calendar_type": "FT",
            "start_date": start.isoformat(),
            "duration": "30",
            "contact_name": "ana gomez",
            "contact_email": "Ana@Example.org",
            "contact_phone": "+570000",
        },
    ).json()

    assert body["success"] is True and body["event_id"] == "evt1"
    assert body["event_link"] == "https://cal/evt1" and body["meet_link"] == "https://meet/x"
    assert world.created["summary"] == "Visit - Ana Gomez - +570000"
    assert world.created["attendee_email"] == "ana@example.org"


def test_book_refuses_the_lunch_gap_and_busy_times(world):
    """A start in the gap between the windows, or over an existing event, is refused."""
    day = monday()
    payload = {"calendar_type": "FT", "duration": "30", "contact_name": "Ana", "contact_email": "a@b.co"}

    gap = world.client.post("/book-appointment-google", json={**payload, "start_date": at(day, 12, 30).isoformat()}).json()
    assert gap["reason"] == "invalid_hour"

    world.busy = [(at(day, 9).astimezone(UTC), at(day, 9, 30).astimezone(UTC))]
    taken = world.client.post("/book-appointment-google", json={**payload, "start_date": at(day, 9).isoformat()}).json()
    assert taken["reason"] == "slot_taken"
    assert world.created == {}


def test_find_prefers_the_phone_and_edit_and_cancel_work(world):
    """Find matches by phone, edit moves the event inside the windows, cancel deletes it."""
    day = monday()
    world.events = [
        {"id": "e1", "summary": "Visit - Ana Gomez - +573001112233", "start": {"dateTime": at(day, 9).isoformat()}},
        {"id": "e2", "summary": "Visit - Luis Perez - +573009998877", "start": {"dateTime": at(day, 10).isoformat()}},
    ]
    found = world.client.post(
        "/find-appointment-google", json={"calendar_type": "FT", "contact_phone": "+57 300 111 2233"}
    ).json()
    assert [a["event_id"] for a in found["appointments"]] == ["e1"]

    world.events = [{"id": "e1", "start": {"dateTime": at(day, 9).isoformat()}}]
    edited = world.client.post(
        "/edit-appointment-google",
        json={"calendar_type": "FT", "event_id": "e1", "new_start_date": at(day, 15).isoformat(), "new_duration": "30"},
    ).json()
    assert edited["success"] is True and world.updated["event_id"] == "e1"

    outside = world.client.post(
        "/edit-appointment-google", json={"calendar_type": "FT", "event_id": "e1", "new_start_date": at(day, 12, 30).isoformat()}
    ).json()
    assert outside["success"] is False and "business hours" in outside["errors"]

    cancelled = world.client.post("/cancel-appointment-google", json={"calendar_type": "FT", "event_id": "e1"}).json()
    assert cancelled["success"] is True and world.deleted == ["e1"]
