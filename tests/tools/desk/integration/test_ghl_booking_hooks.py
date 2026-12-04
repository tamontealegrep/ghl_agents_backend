"""Family Aims on the shared GHL tools: what its hooks add around booking, finding, rescheduling and cancelling."""

from desk.api.v1.endpoints import ghl_scheduling as endpoint
from desk.services import booking_extras, slot_engine
from fastapi.testclient import TestClient

from agent_backend import ghl_calendar
from tests.tools.apps import desk_app as app
from tests.tools.desk.integration.test_ghl_slot_parameters import _at, _day, _event, _iso, _settings

client = TestClient(app)


def _book_payload(start, **extra):
    return {
        "calendar_type": "FT",
        "start_date": start.isoformat(),
        "duration": "30",
        "contact_name": "ana perez",
        "contact_email": "Ana.Perez@gmail.com",
        "contact_phone": "+570000000",
        "contact_id": "c1",
        "language": "ES",
        "iana_timezone": "America/Bogota",
        **extra,
    }


def _prepare(monkeypatch, start, created=None):
    seen = {}

    async def _free(*args, **kwargs):
        return [_iso(start)]

    async def _events(**kwargs):
        return {"events": []}

    async def _create(**kwargs):
        seen["create"] = kwargs
        return created or {"id": "evt1", "address": "https://meet.google.com/abc"}

    monkeypatch.setattr(endpoint, "get_settings", lambda: _settings())
    monkeypatch.setattr(ghl_calendar, "get_available_slots", _free)
    monkeypatch.setattr(ghl_calendar, "list_events", _events)
    monkeypatch.setattr(ghl_calendar, "create_appointment", _create)
    monkeypatch.setattr(slot_engine, "is_holiday", lambda y, m, d: False)
    return seen


def test_booking_returns_family_aims_links_and_title(monkeypatch):
    """A booking is titled the Family Aims way and answers with the add-to-calendar link."""
    start = _at(_day(), 9)
    seen = _prepare(monkeypatch, start)

    async def _no_notice(*args, **kwargs):
        return None

    monkeypatch.setattr(booking_extras, "notify_booking", _no_notice)

    body = client.post("/api/v1/book-appointment-ghl", json=_book_payload(start)).json()

    assert body["success"] is True and body["event_id"] == "evt1"
    assert seen["create"]["title"] == "Family Aims (FT) and Ana Perez"
    assert seen["create"]["contact_id"] == "c1"
    assert body["calendar_link"].startswith("https://")
    assert body["meet_link"] == "https://meet.google.com/abc"
    # no Gmail credentials: the confirmation e-mail fails after the booking, and says so without undoing it
    assert "email notification failed" in body["errors"]


def test_booking_with_an_invalid_email_is_refused_before_creating(monkeypatch):
    """The confirmation e-mail goes to the contact, so an unusable address stops the booking."""
    start = _at(_day(), 9)
    seen = _prepare(monkeypatch, start)

    body = client.post("/api/v1/book-appointment-ghl", json=_book_payload(start, contact_email="nope")).json()

    assert body["success"] is False and body["reason"] == "invalid_email"
    assert "create" not in seen


def test_find_answers_in_english_with_the_calendar(monkeypatch):
    """Found appointments carry the calendar and the English date Family Aims shows."""
    day = _day()

    async def _events(**kwargs):
        return {"events": [{**_event(_at(day, 9), _at(day, 9, 30)), "contactId": "c1", "title": "Family Aims (FT) and Ana"}]}

    monkeypatch.setattr(endpoint, "get_settings", lambda: _settings())
    monkeypatch.setattr(ghl_calendar, "list_events", _events)

    body = client.post(
        "/api/v1/find-appointment-ghl",
        json={"calendar_type": "FT", "contact_name": "Ana Perez", "contact_id": "c1", "iana_timezone": "America/Bogota"},
    ).json()

    assert body["success"] is True
    assert body["appointments"][0]["calendar_type"] == "FT"
    assert " at 09:00" in body["appointments"][0]["start_time"]


def test_cancel_deletes_in_ghl(monkeypatch):
    """Cancelling goes through the shared tool and reports success."""
    seen = {}

    async def _delete(token, event_id):
        seen["id"] = event_id
        return True

    monkeypatch.setattr(endpoint, "get_settings", lambda: _settings())
    monkeypatch.setattr(ghl_calendar, "delete_appointment", _delete)

    body = client.post("/api/v1/cancel-appointment-ghl", json={"event_id": "evt9", "calendar_type": "FT"}).json()

    assert body["success"] is True and seen["id"] == "evt9"
