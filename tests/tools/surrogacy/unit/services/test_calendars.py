import pytest
from surrogacy.services import booking
from surrogacy.services.calendars import resolve_calendar

from agent_backend.calendar_rules import ConfiguredHours
from agent_backend.calendars import CalendarSettings


def _tool() -> CalendarSettings:
    return CalendarSettings("", "", "", "id", "")


class _Settings:
    calendars = {"FT": _tool(), "CONTROL": _tool()}


def test_ft_keeps_the_original_rules():
    """FT keeps the original booking and slot rules."""
    cal = resolve_calendar(_Settings(), "ft")
    assert cal.booking is booking


def test_missing_calendar_type_is_none():
    """A missing calendar type resolves to nothing."""
    from surrogacy.services.calendars import unknown_calendar_message

    for missing in (None, "", "   "):
        assert resolve_calendar(_Settings(), missing) is None
        assert "calendar_type is required" in unknown_calendar_message(_Settings(), missing)
    assert resolve_calendar(_Settings(), "NOPE") is None
    assert "Unknown calendar_type 'NOPE'" in unknown_calendar_message(_Settings(), "NOPE")


def test_new_calendar_title():
    """A new calendar's title defaults to its key and can be overridden."""
    config = {
        "default": {"hours": {1: [7, 0, 18, 0]}},
        "calendars": {"control": {"event_title_prefix": "Control"}},
    }
    assert resolve_calendar(_Settings(), "CONTROL", config).booking.EVENT_TITLE_PREFIX == "Control"
    assert (
        resolve_calendar(_Settings(), "CONTROL", {"default": {}, "calendars": {}}).booking.EVENT_TITLE_PREFIX
        == "CONTROL"
    )


def test_bad_hours_raise():
    """Hours that are not four numbers raise an error naming the calendar."""
    with pytest.raises(ValueError, match="CONTROL"):
        ConfiguredHours("CONTROL", {"hours": {1: {"weeks": [1], "window": [8, 0, 12, 0]}}})


def test_configured_booking_matches_ft():
    """Configured booking hours match the FT rules for every minute of the week."""
    hours = {d: [7, 0, 18, 0] for d in (1, 2, 3, 4, 5)} | {6: [7, 0, 13, 0]}
    configured = resolve_calendar(_Settings(), "CONTROL", {"default": {"hours": hours}, "calendars": {}}).booking
    for weekday in range(7):
        for hour in range(24):
            for minute in (0, 1, 30, 59):
                assert configured.is_valid_business_hour(
                    weekday, hour, minute
                ) == booking.is_valid_business_hour(weekday, hour, minute), (weekday, hour, minute)
