"""The calendar rules both companies share: opening windows (a lunch is the gap between two), holidays, messages."""

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from agent_backend.calendar_rules import (
    ConfiguredHours,
    merged_rules,
    slot_in_hours,
    unknown_calendar_message,
)

BOGOTA = ZoneInfo("America/Bogota")


def test_several_windows_leave_the_gap_closed():
    """Two windows in a day are both open; the gap between them (lunch) is not bookable."""
    hours = ConfiguredHours("X", {"hours": {1: [[8, 0, 12, 0], [14, 0, 18, 0]]}})
    assert hours.window(1, 5) == [(8, 0, 12, 0), (14, 0, 18, 0)]
    assert hours.is_valid_business_hour(1, 15, 0) and not hours.is_valid_business_hour(1, 12, 30)
    assert hours.window(2, 5) == []


def test_slot_must_fit_inside_one_window():
    """A slot that crosses the gap between two windows does not fit."""
    hours = ConfiguredHours("X", {"hours": {1: [[8, 0, 12, 0], [14, 0, 18, 0]]}})
    monday = lambda h, m: datetime(2026, 12, 7, h, m, tzinfo=BOGOTA)  # noqa: E731
    assert slot_in_hours(hours, monday(11, 30), monday(12, 0), BOGOTA)
    assert not slot_in_hours(hours, monday(11, 40), monday(12, 10), BOGOTA)
    assert not slot_in_hours(hours, monday(12, 0), monday(12, 30), BOGOTA)
    assert slot_in_hours(hours, monday(14, 0), monday(14, 30), BOGOTA)


def test_bad_window_is_rejected():
    """A window that is not four numbers fails at load time."""
    with pytest.raises(ValueError):
        ConfiguredHours("X", {"hours": {1: {"weeks": [1], "window": [8, 0, 12, 0]}}})
    with pytest.raises(ValueError):
        ConfiguredHours("X", {"hours": {1: [8, 0, 12]}})


def test_holiday_uses_the_colombian_list_by_default():
    """A holiday of Colombia is a closed day; a company may pass its own test."""
    assert ConfiguredHours("X", {}).is_holiday(2026, 12, 25)
    assert not ConfiguredHours("X", {}, holiday_fn=lambda y, m, d: False).is_holiday(2026, 12, 25)
    hours = ConfiguredHours("X", {"hours": {5: [8, 0, 17, 0]}})
    assert not slot_in_hours(hours, datetime(2026, 12, 25, 9, tzinfo=BOGOTA), datetime(2026, 12, 25, 9, 30, tzinfo=BOGOTA), BOGOTA)


def test_merged_rules_and_messages():
    """Calendar entries override the default block; messages list the valid keys."""
    cfg = {"default": {"a": 1, "b": 2}, "calendars": {"ft": {"b": 3}}}
    assert merged_rules(cfg, "FT") == {"a": 1, "b": 3}
    settings = SimpleNamespace(calendars={"FT": 1})
    assert "Unknown calendar_type 'x'" in unknown_calendar_message(settings, "x")
    assert "calendar_type is required" in unknown_calendar_message(settings, "")
    assert "calendar_type is required" in unknown_calendar_message(settings, None)
