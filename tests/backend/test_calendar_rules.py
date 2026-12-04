"""The calendar rules both companies share: hours with several windows, lunch, holidays and error messages."""

from types import SimpleNamespace

import pytest

from agent_backend.calendar_rules import ConfiguredHours, merged_rules, unknown_calendar_message


def test_several_windows_and_lunch():
    """Two windows in a day are both open; the lunch hours are not bookable."""
    rules = {"hours": {1: [[8, 0, 12, 0], [14, 0, 18, 0]]}, "lunch_break": {"start_hour": 12, "end_hour": 14}}
    hours = ConfiguredHours("X", rules)
    assert hours.window(1, 5) == [(8, 0, 12, 0), (14, 0, 18, 0)]
    assert hours.closing_hour(1) == (18, 0)
    assert hours.is_valid_business_hour(1, 15, 0) and not hours.is_valid_business_hour(1, 12, 30)
    assert hours.window(2, 5) == [] and hours.closing_hour(2) == (17, 0)


def test_no_lunch_unless_declared_or_defaulted():
    """Without a lunch block nothing is excluded, unless the company gives a default."""
    rules = {"hours": {1: [8, 0, 18, 0]}}
    assert not ConfiguredHours("X", rules).lunch_break(12 * 60, 12 * 60 + 30)
    assert ConfiguredHours("X", rules, default_lunch=(12, 13)).lunch_break(12 * 60, 12 * 60 + 30)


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


def test_merged_rules_and_messages():
    """Calendar entries override the default block; messages list the valid keys."""
    cfg = {"default": {"a": 1, "b": 2}, "calendars": {"ft": {"b": 3}}}
    assert merged_rules(cfg, "FT") == {"a": 1, "b": 3}
    settings = SimpleNamespace(calendars={"FT": 1})
    assert "Unknown calendar_type 'x'" in unknown_calendar_message(settings, "x")
    assert "is required" in unknown_calendar_message(settings, "", required=True)
    assert "Unknown" in unknown_calendar_message(settings, "")


def test_calendar_without_lunch_overrides_the_default_block():
    """'lunch_break: null' in a calendar removes the lunch the default block declares."""
    cfg = {
        "default": {"hours": {1: [8, 0, 17, 0]}, "lunch_break": {"start_hour": 12, "end_hour": 13}},
        "calendars": {"ft": {"lunch_break": None}, "other": {}},
    }
    assert not ConfiguredHours("FT", merged_rules(cfg, "ft")).lunch_break(12 * 60, 12 * 60 + 30)
    assert ConfiguredHours("OTHER", merged_rules(cfg, "other")).lunch_break(12 * 60, 12 * 60 + 30)
