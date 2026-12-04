"""The shared GoHighLevel scheduling tools, with a fake company and a fake GHL."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_backend import ghl_calendar, ghl_scheduling
from agent_backend.calendars import load_calendar_settings
from agent_backend.ghl_schedule import clear_cache
from agent_backend.ghl_scheduling import GhlSchedulingHooks, build_ghl_scheduling_router

BOGOTA = ZoneInfo("America/Bogota")


class Hours:
    def window(self, weekday, day):
        return (7, 0, 17, 0) if 1 <= weekday <= 5 else None

    def is_lunch(self, start, end):
        return start.hour * 60 + start.minute < 13 * 60 and end.hour * 60 + end.minute > 12 * 60

    def is_holiday(self, year, month, day):
        return False


class Booking:
    EVENT_TITLE_PREFIX = "Visit"
    TITLE_SEPARATOR = " - "

    @staticmethod
    def parse_start_date(raw):
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=BOGOTA)

    @staticmethod
    def parse_duration_minutes(raw, default=10):
        return int(raw) if raw and raw.strip().isdigit() else default

    @staticmethod
    def format_contact_name(raw):
        return " ".join(w.capitalize() for w in raw.split())

    @staticmethod
    def is_valid_business_hour(weekday, hour, minute):
        return 1 <= weekday <= 5 and 7 <= hour < 17


class Cal:
    key = "FT"
    booking = Booking()
    hours = Hours()

    def __init__(self, tool):
        self.tool = tool


GHL_CALENDAR = {
    "slotDuration": 30,
    "slotDurationUnit": "mins",
    "slotInterval": 10,
    "slotIntervalUnit": "mins",
    "preBuffer": None,
    "slotBuffer": 15,
    "slotBufferUnit": "mins",
    "allowBookingAfter": 0,
    "allowBookingAfterUnit": "days",
    "allowBookingFor": 14,
    "allowBookingForUnit": "days",
}


class Env:
    """Everything a test can change; the hooks read it at call time."""

    def __init__(self):
        self.env = {"XX_GHL_CALENDAR_ID_FT": "cal1"}
        self.token = "token"
        self.location = "loc1"
        self.notified = []
        self.notify_result = None
        self.calendar = dict(GHL_CALENDAR)

    @property
    def settings(self):
        class S:
            ghl_token = self.token
            ghl_location_id = self.location

        return S()

    def tool(self):
        return load_calendar_settings("XX", "FT", read_unset_from_ghl=True, environ=self.env)


@pytest.fixture
def world(monkeypatch):
    clear_cache()
    w = Env()

    async def notify(settings, policy, **kwargs):
        w.notified.append(kwargs)
        return w.notify_result

    hooks = GhlSchedulingHooks(
        prefix="XX",
        get_settings=lambda: w.settings,
        resolve_calendar=lambda settings, ct: Cal(w.tool()) if (ct or "").upper() == "FT" else None,
        unknown_calendar_message=lambda settings, ct: f"Unknown calendar_type '{ct}'. Valid values: FT",
        default_earliest=lambda now: now + timedelta(days=1),
        notify_booking=notify,
        business_tz="America/Bogota",
    )
    w.hooks = hooks
    app = FastAPI()
    app.include_router(build_ghl_scheduling_router(hooks))
    w.client = TestClient(app)
    w.calls = {}

    async def get_calendar(token, calendar_id, **kw):
        w.calls["get_calendar"] = w.calls.get("get_calendar", 0) + 1
        return {"calendar": w.calendar}

    monkeypatch.setattr(ghl_calendar, "get_calendar", get_calendar)
    w.free, w.events, w.appointment = [], [], {"id": "evt1"}

    async def free_slots(token, calendar_id, start, end, tz="America/Bogota", **kw):
        w.calls["free"] = {"start": start, "end": end, "kw": kw}
        return [iso(m) for m in w.free]

    async def list_events(**kw):
        w.calls["list_events"] = w.calls.get("list_events", 0) + 1
        return {"events": w.events}

    async def upsert(token, location, **kw):
        w.calls["upsert"] = kw
        return {"contact": {"id": "c1"}}

    async def create(**kw):
        w.calls["create"] = kw
        if getattr(w, "create_error", None):
            raise w.create_error
        return {"appointment": w.appointment}

    async def update(**kw):
        w.calls["update"] = kw
        return {"id": kw["appointment_id"]}

    async def delete(token, appointment_id, **kw):
        w.calls["delete"] = appointment_id
        return True

    w.crm = {}

    async def get_contact(token, contact_id, **kw):
        w.calls["get_contact"] = contact_id
        return w.crm

    monkeypatch.setattr(ghl_calendar, "get_contact", get_contact)
    monkeypatch.setattr(ghl_calendar, "get_available_slots", free_slots)
    monkeypatch.setattr(ghl_calendar, "list_events", list_events)
    monkeypatch.setattr(ghl_calendar, "upsert_contact", upsert)
    monkeypatch.setattr(ghl_calendar, "create_appointment", create)
    monkeypatch.setattr(ghl_calendar, "update_appointment", update)
    monkeypatch.setattr(ghl_calendar, "delete_appointment", delete)
    monkeypatch.setattr(
        ghl_calendar, "extract_appointment", lambda created: created.get("appointment", created)
    )
    monkeypatch.setattr(ghl_calendar, "get_meet_link", lambda created: None)
    return w


def day(iso_weekday=4, min_days=3):
    d = datetime.now(BOGOTA).date() + timedelta(days=min_days)
    while d.isoweekday() != iso_weekday:
        d += timedelta(days=1)
    return d


def at(d, hour, minute=0):
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=BOGOTA)


def iso(moment):
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def event(start, end, event_id="e1", **extra):
    return {"id": event_id, "startTime": iso(start), "endTime": iso(end), **extra}


def starts(body):
    return [s["start_co"][11:16] for s in body["available_slots"]]


# --------------------------------------------------------------------------- common


def test_calendar_type_is_validated(world):
    """The calendar type is required and unknown values are rejected."""
    for tool in ("get-available-slots-ghl", "find-appointment-ghl", "cancel-appointment-ghl"):
        body = world.client.post(f"/{tool}", json={"event_id": "e", "contact_name": "Ana"}).json()
        assert body["success"] is False and "Unknown calendar_type" in body["errors"], tool


@pytest.mark.parametrize(
    ("attr", "value", "expected"),
    [("token", "", "GHL_TOKEN"), ("location", "", "GHL_LOCATION_ID")],
)
def test_missing_company_configuration_is_named(world, attr, value, expected):
    """A missing company setting is named in the error."""
    setattr(world, attr, value)
    body = world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"}).json()
    assert body["success"] is False and expected in body["errors"]


def test_missing_calendar_id_names_the_variable(world):
    """A missing calendar id names the variable to set."""
    world.env = {"XX_DURATION_MINUTES_FT": "30"}
    body = world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"}).json()
    assert "XX_GHL_CALENDAR_ID_FT" in body["errors"]


# --------------------------------------------------------------------------- slots


def test_slots_use_ghl_buffers(world):
    """Slots use the GHL calendar's buffers and drop those inside them."""
    d = day()
    world.free = [at(d, 9, 30), at(d, 9, 40), at(d, 10, 0)]
    world.events = [event(at(d, 9, 0), at(d, 9, 30))]

    body = world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"}).json()

    # GHL's post buffer is 15 minutes: 09:30 and 09:40 are inside 09:30-09:45, 10:00 is free.
    assert starts(body) == ["10:00"]
    assert world.calls["get_calendar"] == 1


def test_duration_sent_only_from_env(world):
    """Duration is sent to GHL only when it comes from the environment."""
    d = day()
    world.free = [at(d, 9)]
    world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"})
    assert world.calls["free"]["kw"]["duration_minutes"] is None

    world.env["XX_DURATION_MINUTES_FT"] = "20"
    body = world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"}).json()
    assert world.calls["free"]["kw"]["duration_minutes"] == 20
    assert "end_co" not in body["available_slots"][0] and "end_local" not in body["available_slots"][0]


def test_slots_outside_hours_dropped(world):
    """Slots outside opening hours or during lunch are dropped."""
    d = day()
    # 11:30-12:00 ends when lunch starts (offered); 11:40-12:10 overlaps it (dropped); 12:50-13:20 overlaps its end.
    world.free = [
        at(d, 6, 30),
        at(d, 9),
        at(d, 11, 30),
        at(d, 11, 40),
        at(d, 12, 10),
        at(d, 12, 50),
        at(d, 13),
        at(d, 17),
        at(day(6), 9),
    ]
    world.env["XX_POST_BUFFER_MINUTES_FT"] = "0"
    body = world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"}).json()
    assert starts(body) == ["09:00", "11:30", "13:00"]


def test_interval_from_the_env_thins_the_slots(world):
    """The interval from the environment thins out the slots."""
    d = day()
    world.free = [at(d, 9, m) for m in (0, 10, 20, 30, 40)]
    world.env["XX_INTERVAL_MINUTES_FT"] = "30"
    world.env["XX_POST_BUFFER_MINUTES_FT"] = "0"
    assert starts(world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"}).json()) == [
        "09:00",
        "09:30",
    ]


def test_ghl_min_notice_sets_search_start(world):
    """Minimum notice from GHL sets where the slot search starts."""
    world.calendar["allowBookingAfter"] = 3
    world.calendar["allowBookingAfterUnit"] = "days"
    world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"})
    asked = world.calls["free"]["start"]
    assert abs((asked - datetime.now(UTC) - timedelta(days=3)).total_seconds()) < 60


def test_no_min_notice_in_ghl_uses_the_company_rule(world):
    """A GHL calendar with no minimum notice (empty or 0) leaves the search start to the company's own rule."""
    world.calendar["allowBookingAfter"] = 0
    world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"})
    asked = world.calls["free"]["start"]
    assert abs((asked - datetime.now(UTC) - timedelta(days=1)).total_seconds()) < 60  # the test company's rule: +1 day


def test_date_range_over_ghl_limit_rejected(world):
    """A date range above GHL's limit is rejected."""
    world.env["XX_DATE_RANGE_DAYS_FT"] = "45"
    body = world.client.post("/get-available-slots-ghl", json={"calendar_type": "FT"}).json()
    assert "XX_DATE_RANGE_DAYS_FT" in body["errors"] and "31" in body["errors"]


# --------------------------------------------------------------------------- book


def book(world, start, **overrides):
    payload = {
        "calendar_type": "FT",
        "start_date": start.isoformat(),
        "duration": "99",
        "contact_name": "ana gomez",
        "contact_email": "Ana@Gmail.com",
        "contact_phone": "+573000000000",
        "contact_id": "c1",
    }
    payload.update(overrides)
    return world.client.post("/book-appointment-ghl", json=payload).json()


def test_booking_creates_and_notifies(world):
    """Booking creates the appointment with the calendar's duration and notifies the team."""
    start = at(day(), 9)
    world.free = [start]

    body = book(world, start)

    assert body["success"] is True and body["event_id"] == "evt1" and body["errors"] is None
    created = world.calls["create"]
    assert created["title"] == "Visit - Ana Gomez - +573000000000"
    assert (created["end_dt"] - created["start_dt"]) == timedelta(
        minutes=30
    )  # GHL's duration, not the request's "99"
    assert created["appointment_status"] == "confirmed" and created["to_notify"] is False
    assert world.calls["create"]["contact_id"] == "c1" and "upsert" not in world.calls
    assert world.notified and world.notified[0]["contact_name"] == "Ana Gomez"


def test_booking_returns_the_labels_in_english(world):
    """A successful booking returns the date in English and the time in the format asked, in her time zone."""
    start = at(day(), 9, 50)
    world.free = [start]

    body = book(world, start)

    local = start.astimezone(ZoneInfo("America/Bogota"))
    weekday = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[local.weekday()]
    assert body["appointment_date"].startswith(f"{weekday}, ")
    assert body["appointment_date"].endswith(f" {local.day}, {local.year}")
    assert body["appointment_time"] == "09:50 AM"  # 12h is the default


def test_booking_time_format_can_be_24_hours(world):
    """With time_format 24h the time has no AM/PM."""
    start = at(day(), 14, 10)
    world.free = [start]

    assert book(world, start, time_format="24h")["appointment_time"] == "14:10"
    assert book(world, start, time_format="12h")["appointment_time"] == "02:10 PM"


def test_a_failed_booking_has_no_labels(world):
    """Without a booking there are no labels."""
    body = book(world, datetime.now(UTC) - timedelta(days=1))
    assert body["success"] is False and body["appointment_date"] is None and body["appointment_time"] is None


def test_notification_failure_keeps_booking(world):
    """A notification failure does not fail the booking."""
    start = at(day(), 9)
    world.free = [start]
    world.notify_result = "notification failed"
    body = book(world, start)
    assert body["success"] is True and body["errors"] == "notification failed"


@pytest.mark.parametrize(
    ("start", "reason"),
    [
        (lambda: at(day(), 9) - timedelta(days=60), "past_date"),
        (lambda: at(day(), 20), "invalid_hour"),
        (lambda: at(day(6), 9), "invalid_hour"),
        (lambda: at(day(min_days=40), 9), "invalid_hour"),  # beyond the booking window
    ],
)
def test_booking_rejected_by_date_and_hours(world, start, reason):
    """Dates and hours that are not allowed are rejected with a reason."""
    body = book(world, start())
    assert body["success"] is False and body["reason"] == reason


def test_unoffered_time_is_slot_taken(world):
    """A time GHL does not offer is reported as slot_taken."""
    start = at(day(), 9)
    world.free = [at(day(), 10)]
    assert book(world, start)["reason"] == "slot_taken"


def test_booking_refused_inside_buffer(world):
    """Booking inside another appointment's buffer is refused."""
    d = day()
    start = at(d, 9, 40)
    world.free = [start]  # GHL still lists it (e.g. its buffer is not configured)
    world.events = [event(at(d, 9, 0), at(d, 9, 30))]
    assert book(world, start)["reason"] == "slot_taken"


def test_booking_needs_an_email_or_a_phone(world):
    """Booking needs an email or a phone."""
    start = at(day(), 9)
    world.free = [start]
    body = book(world, start, contact_email="", contact_phone="")
    assert body["success"] is False and "required" in body["errors"]


def test_booking_takes_missing_contact_data_from_the_crm(world):
    """Without name, email and phone the booking reads them from the GHL contact."""
    start = at(day(), 9)
    world.free = [start]
    world.crm = {"firstName": "ana", "lastName": "perez", "email": "Ana@Example.com", "phone": "+573001112233"}
    body = book(world, start, contact_name=None, contact_email=None, contact_phone=None)
    assert body["success"] is True
    assert world.calls["get_contact"] == "c1"
    assert "Ana Perez" in str(world.calls["create"]) and "+573001112233" in str(world.calls["create"])


def test_ghl_400_is_slot_taken(world):
    """A GHL 400 is reported as slot_taken with its message."""
    start = at(day(), 9)
    world.free = [start]
    request = httpx.Request("POST", "https://x")
    world.create_error = httpx.HTTPStatusError(
        "bad",
        request=request,
        response=httpx.Response(400, request=request, json={"message": "slot unavailable"}),
    )
    body = book(world, start)
    assert body["reason"] == "slot_taken" and "slot unavailable" in body["errors"]


# --------------------------------------------------------------------------- find / edit / cancel


def test_find_matches_and_skips_cancelled(world):
    """Find matches by contact id and title and skips cancelled ones."""
    d = day()
    world.events = [
        event(at(d, 9), at(d, 9, 30), "by_contact", title="Whatever", contactId="c1"),
        event(at(d, 10), at(d, 10, 30), "by_title", title="Visit - Ana Gomez - +57300"),
        event(
            at(d, 11), at(d, 11, 30), "cancelled", title="Visit - Ana Gomez", appointmentStatus="cancelled"
        ),
        event(at(d, 12), at(d, 12, 30), "other", title="Visit - Luis Ruiz"),
    ]
    body = world.client.post(
        "/find-appointment-ghl",
        json={
            "calendar_type": "FT",
            "contact_id": "c1",
            "contact_name": "Ana Gomez",
            "contact_email": "ana@gmail.com",
        },
    ).json()
    assert body["success"] is True
    assert [a["event_id"] for a in body["appointments"]] == ["by_contact", "by_title"]


def test_find_by_phone_digits_in_the_title(world):
    """Find matches a phone's digits inside the title."""
    d = day()
    world.events = [event(at(d, 9), at(d, 9, 30), "x", title="Visit - Ana - +57 300 123 4567")]
    body = world.client.post(
        "/find-appointment-ghl",
        json={"calendar_type": "FT", "contact_id": "c1", "contact_phone": "3001234567"},
    ).json()
    assert [a["event_id"] for a in body["appointments"]] == ["x"]


def test_find_validates_input_and_empty(world):
    """Find validates its input and reports an empty result."""
    assert (
        "not in a valid format"
        in world.client.post(
            "/find-appointment-ghl", json={"calendar_type": "FT", "contact_id": "c1", "contact_email": "nope"}
        ).json()["errors"]
    )
    assert (
        "No appointments found"
        in world.client.post(
            "/find-appointment-ghl",
            json={"calendar_type": "FT", "contact_id": "c1", "contact_name": "Nadie Aqui"},
        ).json()["errors"]
    )


def test_edit_moves_but_respects_buffers(world):
    """Edit reschedules an appointment but not into another one's buffer."""
    d = day()
    world.events = [event(at(d, 9), at(d, 9, 30), "other"), event(at(d, 14), at(d, 14, 30), "mine")]
    refused = world.client.post(
        "/edit-appointment-ghl",
        json={"calendar_type": "FT", "event_id": "mine", "new_start_date": at(d, 9, 40).isoformat()},
    ).json()
    assert refused["success"] is False and "already taken" in refused["errors"]

    ok = world.client.post(
        "/edit-appointment-ghl",
        json={"calendar_type": "FT", "event_id": "mine", "new_start_date": at(d, 10).isoformat()},
    ).json()
    assert ok["success"] is True and "rescheduled" in ok["message"] and ok["new_duration"] == "30"
    assert world.calls["update"]["appointment_id"] == "mine"
    assert world.calls["update"]["end_dt"] - world.calls["update"]["start_dt"] == timedelta(minutes=30)


def test_cancel_deletes_the_appointment(world):
    """Cancel deletes the appointment."""
    body = world.client.post(
        "/cancel-appointment-ghl", json={"calendar_type": "FT", "event_id": "evt9"}
    ).json()
    assert body["success"] is True and world.calls["delete"] == "evt9"


def test_shared_module_has_no_company_names():
    """The shared scheduling module contains no company names."""
    source = open(ghl_scheduling.__file__, encoding="utf-8").read().lower()
    assert "babynova" not in source and "family aims" not in source and "family_aims" not in source


def test_booking_uses_the_conversations_contact_and_never_looks_one_up(world):
    """An e-mail or phone that belongs to another contact must not move the appointment to that person."""
    start = at(day(min_days=3), 9)
    world.free = [start]

    body = book(world, start, contact_id="F2FikaF1uvDozXJIcRB1")

    assert body["success"] is True
    assert world.calls["create"]["contact_id"] == "F2FikaF1uvDozXJIcRB1"
    assert "upsert" not in world.calls  # nobody is looked up or updated by e-mail/phone


@pytest.mark.parametrize("contact_id", [None, "", "   "])
def test_booking_needs_contact_id(world, contact_id):
    """Booking without a contact id fails before calling GHL."""
    start = at(day(min_days=3), 9)
    world.free = [start]

    body = book(world, start, contact_id=contact_id)

    assert body["success"] is False and body["reason"] == "missing_contact_id"
    assert "contact_id is required" in body["errors"]
    assert world.calls == {}  # no availability check, no contact lookup, no appointment


def test_find_uses_conversation_contact(world):
    """Find searches by the conversation's contact id."""
    d = day()
    world.events = [
        event(at(d, 9), at(d, 9, 30), "mine", title="Whatever", contactId="F2FikaF1uvDozXJIcRB1"),
        event(at(d, 10), at(d, 10, 30), "theirs", title="Whatever", contactId="someone-else"),
    ]

    body = world.client.post(
        "/find-appointment-ghl",
        json={
            "calendar_type": "FT",
            "contact_email": "shared@mail.com",
            "contact_id": "F2FikaF1uvDozXJIcRB1",
        },
    ).json()

    assert [a["event_id"] for a in body["appointments"]] == ["mine"]
    assert "upsert" not in world.calls


@pytest.mark.parametrize("payload", [{}, {"contact_id": ""}, {"contact_id": "  "}])
def test_find_needs_contact_id(world, payload):
    """Find without a contact id fails before calling GHL."""
    body = world.client.post(
        "/find-appointment-ghl", json={"calendar_type": "FT", "contact_name": "Ana Gomez", **payload}
    ).json()

    assert body["success"] is False and "contact_id is required" in body["errors"]
    assert world.calls == {}


# --------------------------------------------------------------------------- choosing the tools


def _paths(router):
    return [route.path for route in router.routes]


def test_router_exposes_the_five_tools_by_default(world):
    """Without ``tools`` the router has the five tools."""
    from agent_backend.ghl_scheduling import TOOL_ROUTES, build_ghl_scheduling_router

    assert sorted(_paths(build_ghl_scheduling_router(world.hooks))) == sorted(TOOL_ROUTES.values())


def test_router_can_expose_only_some_tools(world):
    """A company that keeps its own booking asks only for the availability tool."""
    from agent_backend.ghl_scheduling import build_ghl_scheduling_router

    assert _paths(build_ghl_scheduling_router(world.hooks, tools=("slots",))) == ["/get-available-slots-ghl"]


def test_router_rejects_an_unknown_tool(world):
    """A misspelled tool name fails when the router is built, not when the first call arrives."""
    import pytest

    from agent_backend.ghl_scheduling import build_ghl_scheduling_router

    with pytest.raises(ValueError, match="Unknown scheduling tools"):
        build_ghl_scheduling_router(world.hooks, tools=("slots", "book_it"))
