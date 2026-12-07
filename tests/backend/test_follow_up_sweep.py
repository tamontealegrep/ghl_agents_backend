"""The follow-up sweep nudges a contact who went quiet, once per silence, from the longest silence to the shortest."""

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest

from agent_backend.app import _terminal_state_ids
from agent_backend.bundle import AgentConfig, FollowUpConfig, discover_bundles
from agent_backend.channels.ghl import closing_sweep
from agent_backend.channels.ghl.client import GhlClientConfig
from agent_backend.channels.ghl.config import CompiledAgentGhlConfig, FollowUp

ROOT = Path(__file__).resolve().parents[2]
HOUR = timedelta(hours=1)
TWELVE = timedelta(hours=12)


def _cfg(follow_ups) -> CompiledAgentGhlConfig:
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
        follow_ups=tuple(follow_ups),
        terminal_states=frozenset({"END"}),
    )


def _row(contact="c1", channel="WHATSAPP", language=None):
    return {
        "thread_id": f"agent:loc:{contact}",
        "contact_id": contact,
        "location_id": "loc",
        "channel": channel,
        "preferred_language": language,
    }


@pytest.fixture
def swept(monkeypatch):
    """Patches the database and GHL; `due` maps a follow-up index to the rows its claim returns."""
    state = {"due": {}, "claims": [], "sent": [], "reset": [], "fail": False}

    def claim(slug, step, after, lookback, terminal):
        state["claims"].append((step, after, terminal))
        return state["due"].get(step, [])

    async def send(**kwargs):
        if state["fail"]:
            raise RuntimeError("ghl down")
        state["sent"].append(kwargs)

    monkeypatch.setattr(closing_sweep, "claim_conversations_needing_follow_up", claim)
    monkeypatch.setattr(closing_sweep, "send_ghl_message_async", send)
    monkeypatch.setattr(closing_sweep, "reset_follow_up_claim", lambda *args: state["reset"].append(args))
    return state


FOLLOW_UPS = (FollowUp(after=HOUR, message="first"), FollowUp(after=TWELVE, message="second"))


def test_each_follow_up_sends_its_own_text(swept):
    swept["due"] = {0: [_row("a")], 1: [_row("b")]}
    sent = asyncio.run(closing_sweep.run_follow_up_sweep_once(_cfg(FOLLOW_UPS)))
    assert sent == 2
    assert {call["contact_id"]: call["message"] for call in swept["sent"]} == {"a": "first", "b": "second"}


def test_longest_silence_is_claimed_first_and_terminal_states_are_passed(swept):
    asyncio.run(closing_sweep.run_follow_up_sweep_once(_cfg(FOLLOW_UPS)))
    assert [(step, after) for step, after, _ in swept["claims"]] == [(1, TWELVE), (0, HOUR)]
    assert all(terminal == frozenset({"END"}) for _, _, terminal in swept["claims"])


def test_no_follow_ups_configured_does_nothing(swept):
    assert asyncio.run(closing_sweep.run_follow_up_sweep_once(_cfg(()))) == 0
    assert swept["claims"] == []


def test_widget_messages_go_out_by_whatsapp(swept):
    swept["due"] = {0: [_row(channel="LIVE_CHAT")]}
    asyncio.run(closing_sweep.run_follow_up_sweep_once(_cfg(FOLLOW_UPS[:1])))
    assert swept["sent"][0]["channel"] == "WHATSAPP"


def test_message_per_language(swept):
    follow_up = FollowUp(after=HOUR, message={"es": "hola", "en": "hello"})
    swept["due"] = {0: [_row("a", language="English"), _row("b", language=None)]}
    asyncio.run(closing_sweep.run_follow_up_sweep_once(_cfg((follow_up,))))
    assert {call["contact_id"]: call["message"] for call in swept["sent"]} == {"a": "hello", "b": "hola"}


def test_failed_send_releases_the_claim(swept):
    swept["due"] = {0: [_row("a")]}
    swept["fail"] = True
    assert asyncio.run(closing_sweep.run_follow_up_sweep_once(_cfg(FOLLOW_UPS[:1]))) == 0
    assert swept["reset"] == [("agent", "loc", "a", 0)]


def test_babynova_questions_agent_is_configured_with_the_two_nudges():
    bundles = discover_bundles(ROOT / "companies" / "babynova" / "bundles")
    bundle = next(
        b
        for b in (bundles.values() if isinstance(bundles, dict) else bundles)
        if b.slug == "babynova_surrogate_questions_text"
    )
    follow_ups = sorted(bundle.config.ghl.follow_ups, key=lambda item: item.after_minutes)
    assert [item.after_minutes for item in follow_ups] == [60, 720]
    assert follow_ups[0].message.startswith("¡Hola! 😊 ¿Sigues por aquí?")
    assert follow_ups[1].message.startswith("¡Hola! Queremos asegurarnos")
    assert {"SC__SC_TRUE_END", "Q__SQ_END", "CONVERSATION_END"} <= _terminal_state_ids(bundle)


def test_follow_up_needs_a_positive_wait():
    with pytest.raises(ValueError):
        FollowUpConfig(after_minutes=0, message="x")
    assert AgentConfig().ghl is None
