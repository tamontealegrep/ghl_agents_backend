"""BabyNova mounts the shared GHL scheduling tools with its own calendars, hours and team notification."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from surrogacy.api.v1.endpoints import ghl_scheduling as endpoint
from surrogacy.services import calendars as calendars_service
from surrogacy.services import notifications

from agent_backend import ghl_calendar
from agent_backend.calendars import CalendarSettings
from tests.tools.apps import surrogacy_app as app

client = TestClient(app)
BOGOTA = ZoneInfo("America/Bogota")


class _Gmail:
    google_client_id = google_client_secret = google_refresh_token = "x"
    sender_email = "sender@example.org"


class _Settings:
    ghl_token = "token"
    ghl_location_id = "loc"
    notification_email = "team@example.org"
    gmail = _Gmail()
    calendars = {
        "FT": CalendarSettings("", "", "", "primary", "ft-cal", duration_minutes=30, post_buffer_minutes=15),
        "CONTROL": CalendarSettings("", "", "", "", "control-cal", duration_minutes=20),
    }


def _day(iso_weekday: int, min_days: int = 10):
    d = datetime.now(BOGOTA).date() + timedelta(days=min_days)
    while d.isoweekday() != iso_weekday:
        d += timedelta(days=1)
    return d


def _at(d, hour, minute=0):
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=BOGOTA)


def _iso(m):
    return m.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def ghl(monkeypatch):
    state = {"free": [], "events": [], "created": None, "sent": [], "asked_calendar": None}

    async def free_slots(token, calendar_id, start, end, tz="America/Bogota", **kw):
        state["asked_calendar"] = calendar_id
        return [_iso(m) for m in state["free"]]

    async def list_events(**kw):
        return {"events": state["events"]}

    async def upsert(token, location, **kw):
        return {"contact": {"id": "c1"}}

    async def create(**kw):
        state["created"] = kw
        return {"appointment": {"id": "evt1"}}

    async def send(token, sender, to, subject, html):
        state["sent"].append((to, subject))
        return {}

    async def token(*args, **kwargs):
        return "gmail-token"

    monkeypatch.setattr(endpoint, "get_settings", lambda: _Settings())
    monkeypatch.setattr(ghl_calendar, "get_available_slots", free_slots)
    monkeypatch.setattr(ghl_calendar, "list_events", list_events)
    monkeypatch.setattr(ghl_calendar, "upsert_contact", upsert)
    monkeypatch.setattr(ghl_calendar, "create_appointment", create)
    monkeypatch.setattr(ghl_calendar, "extract_appointment", lambda c: c["appointment"])
    monkeypatch.setattr(ghl_calendar, "get_meet_link", lambda c: None)
    monkeypatch.setattr(notifications, "get_access_token", token)
    monkeypatch.setattr(notifications, "send_email", send)
    monkeypatch.setattr(calendars_service.FtHours, "is_holiday", staticmethod(lambda y, m, d: False))
    return state


def _starts(body):
    return [s["start_co"][11:16] for s in body["available_slots"]]


def test_ghl_tools_mounted_with_google():
    """The -ghl tools are mounted next to the -google ones."""
    paths = {p.removeprefix("/api/v1/") for p in app.openapi()["paths"]}
    for tool in (
        "get-available-slots",
        "book-appointment",
        "find-appointment",
        "edit-appointment",
        "cancel-appointment",
    ):
        assert f"{tool}-ghl" in paths and f"{tool}-google" in paths


def test_ft_slots_use_ft_hours_and_calendar(ghl):
    """FT slots use the FT opening hours and its GHL calendar."""
    monday = _day(1)  # FT opens Mondays 07:00-12:00
    ghl["free"] = [_at(monday, 6, 30), _at(monday, 8), _at(monday, 11, 40), _at(monday, 13)]

    body = client.post("/api/v1/get-available-slots-ghl", json={"calendar_type": "FT"}).json()

    assert ghl["asked_calendar"] == "ft-cal"
    assert _starts(body) == ["08:00"]  # 11:40-12:10 ends after closing, 13:00 is outside the window


def test_a_day_with_a_morning_and_an_afternoon_window(ghl, monkeypatch):
    """A day written as two windows offers the slots of both and none between them."""
    monkeypatch.setattr(
        calendars_service.FtHours, "window", staticmethod(lambda weekday, day: [(7, 0, 12, 0), (14, 0, 17, 0)])
    )
    monday = _day(1)
    ghl["free"] = [_at(monday, 6, 40), _at(monday, 7), _at(monday, 11, 30), _at(monday, 11, 40), _at(monday, 12), _at(monday, 13, 30)]
    ghl["free"] += [_at(monday, 14), _at(monday, 16, 30), _at(monday, 16, 40), _at(monday, 17)]

    body = client.post("/api/v1/get-available-slots-ghl", json={"calendar_type": "FT"}).json()

    assert _starts(body) == ["07:00", "11:30", "14:00", "16:30"]  # 11:40 and 16:40 end after their window closes


def test_configured_calendar_default_hours(ghl):
    """A configured calendar uses the default hours of calendars.yaml."""
    wednesday = _day(3)  # FT is closed on Wednesdays; the default hours for new calendars are Monday to Friday
    ghl["free"] = [_at(wednesday, 9), _at(wednesday, 12, 10)]

    body = client.post("/api/v1/get-available-slots-ghl", json={"calendar_type": "control"}).json()

    assert ghl["asked_calendar"] == "control-cal"
    assert _starts(body) == ["09:00"]  # 12:10 falls between the two default windows (lunch)
    assert set(body["available_slots"][0]) == {"start_co", "start_local"}  # no end: a slot ends a fixed duration later

    closed = client.post("/api/v1/get-available-slots-ghl", json={"calendar_type": "FT"}).json()
    assert closed["available_slots"] == []


def test_booking_titles_and_notifies(ghl):
    """Booking titles the appointment and notifies the team."""
    monday = _day(1)
    start = _at(monday, 8)
    ghl["free"] = [start]

    body = client.post(
        "/api/v1/book-appointment-ghl",
        json={
            "contact_id": "c1",
            "calendar_type": "FT",
            "start_date": start.isoformat(),
            "contact_name": "ana gomez",
            "contact_email": "ana@gmail.com",
            "contact_phone": "+573000000000",
        },
    ).json()

    assert body["success"] is True and body["event_id"] == "evt1" and body["errors"] is None
    assert ghl["created"]["title"] == "First Visit - Ana Gomez - +573000000000"
    assert ghl["created"]["calendar_id"] == "ft-cal" and ghl["created"]["location_id"] == "loc"
    assert ghl["sent"] and ghl["sent"][0][0] == "team@example.org"


def test_booking_outside_ft_hours_rejected(ghl):
    """Booking outside the FT booking hours is rejected."""
    sunday = _day(7)
    start = _at(sunday, 9)
    ghl["free"] = [start]
    body = client.post(
        "/api/v1/book-appointment-ghl",
        json={
            "contact_id": "c1",
            "calendar_type": "FT",
            "start_date": start.isoformat(),
            "contact_name": "Ana",
            "contact_email": "a@gmail.com",
            "contact_phone": "1",
        },
    ).json()
    assert body["success"] is False and body["reason"] == "invalid_hour"
