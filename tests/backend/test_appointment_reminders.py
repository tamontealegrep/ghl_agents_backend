"""Reminders before an appointment: the right notice, once, in the contact's language and time zone."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from agent_backend.channels.ghl import closing_sweep
from agent_backend.channels.ghl.client import GhlClientConfig
from agent_backend.channels.ghl.config import (
    AppointmentReminder,
    AppointmentReminders,
    CompiledAgentGhlConfig,
)

REMINDERS = AppointmentReminders(
    calendar_id_env="TEST_CAL",
    location_id_env="TEST_LOC",
    default_timezone="America/Bogota",
    reminders=(
        AppointmentReminder(
            before=timedelta(hours=48), message={"es": "48h {name}|{date}|{time}", "en": "48h en {name}"}
        ),
        AppointmentReminder(before=timedelta(hours=24), message={"es": "24h {name}|{date}|{time}"}),
    ),
)


def _cfg() -> CompiledAgentGhlConfig:
    return CompiledAgentGhlConfig(
        slug="agent",
        path="/hook",
        allowed_phones=frozenset(),
        debounce_seconds=0.1,
        ghl_client_config=lambda: GhlClientConfig(
            base_url="http://ghl.invalid",
            version="1",
            token="t",
            message_history_page_size=20,
            conversation_search_limit=5,
            history_timeout_seconds=5,
            conversation_search_timeout_seconds=5,
            send_message_timeout_seconds=5,
            default_send_type="Live_Chat",
            channel_type_map={"WHATSAPP": "WhatsApp"},
        ),
        enforce_phone_whitelist=False,
        appointment_reminders=REMINDERS,
    )


def _event(hours_ahead, event_id="e1", status="confirmed", booked_hours_ago=200, contact="c1"):
    now = datetime.now(UTC)
    start = now + timedelta(hours=hours_ahead)
    return {
        "id": event_id,
        "contactId": contact,
        "appointmentStatus": status,
        "startTime": start.isoformat(),
        "dateAdded": (now - timedelta(hours=booked_hours_ago)).isoformat(),
    }


@pytest.fixture
def swept(monkeypatch):
    monkeypatch.setenv("TEST_CAL", "cal")
    monkeypatch.setenv("TEST_LOC", "loc")
    state = {
        "events": [],
        "claimed": set(),
        "sent": [],
        "released": [],
        "row": {
            "contact_name": "Ana Pérez",
            "preferred_language": "es",
            "location_id": "loc",
            "slots_summary": {"sc__user_timezone": "Europe/Madrid"},
        },
        "fail": False,
    }

    async def list_events(*args, **kwargs):
        return {"events": state["events"]}

    async def send(**kwargs):
        if state["fail"]:
            raise RuntimeError("ghl down")
        state["sent"].append(kwargs)

    def claim(slug, event_id, start, minutes):
        key = (event_id, start, minutes)
        if key in state["claimed"]:
            return False
        state["claimed"].add(key)
        return True

    monkeypatch.setattr(closing_sweep.ghl_calendar, "list_events", list_events)
    monkeypatch.setattr(closing_sweep, "send_ghl_message_async", send)
    monkeypatch.setattr(closing_sweep, "claim_appointment_reminder", claim)
    monkeypatch.setattr(closing_sweep, "release_appointment_reminder", lambda *a: state["released"].append(a))
    monkeypatch.setattr(closing_sweep, "get_contact_conversation", lambda slug, contact: state["row"])
    return state


def _run():
    return asyncio.run(closing_sweep.run_appointment_reminder_sweep_once(_cfg()))


def test_reminder_goes_out_at_each_notice_with_name_date_and_local_time(swept):
    swept["events"] = [_event(47.5)]
    assert _run() == 1
    message = swept["sent"][0]["message"]
    assert message.startswith("48h Ana|") and "|" in message
    assert swept["sent"][0]["channel"] == "WHATSAPP"
    swept["events"] = [_event(23.5, event_id="e2")]
    assert _run() == 1
    assert swept["sent"][1]["message"].startswith("24h Ana|")


def test_time_is_written_in_the_contacts_own_time_zone(swept):
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=47, minutes=30)
    event = _event(47.5)
    event["startTime"] = start.isoformat()
    swept["events"] = [event]
    _run()
    local = start.astimezone(__import__("zoneinfo").ZoneInfo("Europe/Madrid"))
    assert f"{local.hour % 12 or 12:02d}:{local.minute:02d}" in swept["sent"][0]["message"]


def test_same_reminder_is_never_sent_twice(swept):
    swept["events"] = [_event(47.5)]
    assert _run() == 1
    assert _run() == 0


def test_appointment_far_from_any_notice_gets_nothing(swept):
    swept["events"] = [_event(36), _event(10, event_id="e2"), _event(100, event_id="e3")]
    assert _run() == 0


def test_cancelled_appointment_is_not_reminded(swept):
    swept["events"] = [_event(47.5, status="cancelled")]
    assert _run() == 0


def test_appointment_booked_after_the_notice_passed_skips_that_reminder(swept):
    swept["events"] = [
        _event(47, booked_hours_ago=0.5)
    ]  # booked 30 min ago for 47 h from now: the 48 h notice was never possible
    assert _run() == 0


def test_contact_who_never_talked_to_the_agent_is_not_reminded(swept):
    swept["row"] = None
    swept["events"] = [_event(47.5)]
    assert _run() == 0


def test_language_falls_back_to_spanish_and_unknown_name_is_dropped(swept):
    swept["row"] = {**swept["row"], "preferred_language": None, "contact_name": ""}
    swept["events"] = [_event(47.5)]
    _run()
    assert swept["sent"][0]["message"].startswith("48h|")


def test_failed_send_gives_the_reminder_back_for_a_retry(swept):
    swept["events"] = [_event(47.5)]
    swept["fail"] = True
    assert _run() == 0
    assert len(swept["released"]) == 1


def test_family_aims_text_sends_no_reminders():
    """The reminders are sent from the GHL platform, so the agent's own sweep stays off."""
    from pathlib import Path

    import yaml

    from agent_backend.bundle import AgentConfig

    path = Path(__file__).resolve().parents[2] / "companies/family_aims/bundles/family_aims_sam_text/agent.yaml"
    assert AgentConfig(**yaml.safe_load(path.read_text(encoding="utf-8"))).ghl.appointment_reminders is None
