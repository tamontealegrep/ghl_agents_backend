"""Resolves a ``calendar_type`` request value to a calendar's credentials and rules.

A calendar exists when its id is declared in the environment (see
``core.config.discover_calendar_keys``). FT, like every other calendar, gets its rules from
``config/calendars.yaml``; only the legacy IVF and SUR keys (no longer configured) use their own policy modules.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from agent_backend.calendar_rules import (
    ConfiguredHours,
    available_keys,  # noqa: F401  (re-exported)
    load_rules_file,
    merged_rules,
)
from agent_backend.calendar_rules import (
    unknown_calendar_message as _unknown_calendar_message,
)
from agent_backend.opening_hours import Window

from ..core.config import CALENDARS_PATH, ToolConfig
from . import booking_engine, booking_ivf, booking_sur, slots_ivf, slots_sur

DEFAULT_LUNCH = None  # no lunch break unless calendars.yaml declares one
_BUILTIN_POLICIES = {"IVF": (booking_ivf, slots_ivf), "SUR": (booking_sur, slots_sur)}


@lru_cache
def load_calendars_config() -> dict[str, Any]:
    """Reads ``config/calendars.yaml``.

    Returns:
        The parsed file, or an empty default when the file is missing.
    """
    return load_rules_file(CALENDARS_PATH)


class ConfiguredBooking:
    """Booking rules of a calendar declared in ``calendars.yaml``.

    Attributes:
        AGENT_NAME: Name shown in the confirmation email.
        EVENT_SUMMARY_TAG: Tag in the event title, ``Family Aims (<tag>) and <name>``.
        EMAIL_TEMPLATE_PREFIX: Email template prefix, or ``None`` to send no email.
    """

    def __init__(self, key: str, rules: Mapping[str, Any]) -> None:
        """Builds the rules.

        Args:
            key: Calendar key; the default event tag.
            rules: Merged ``default`` + calendar entry.
        """
        self.AGENT_NAME: str = rules.get("agent_name") or "Family Aims"
        self.EVENT_SUMMARY_TAG: str = rules.get("event_summary_tag") or key
        self.EMAIL_TEMPLATE_PREFIX: str | None = rules.get("email_template_prefix")
        self._hours = ConfiguredHours(key, rules, default_lunch=DEFAULT_LUNCH)

    # The date helpers do not depend on the calendar.
    parse_start_date = staticmethod(booking_engine.parse_start_date)
    parse_duration_minutes = staticmethod(booking_engine.parse_duration_minutes)
    compute_end_date = staticmethod(booking_engine.compute_end_date)
    is_future = staticmethod(booking_engine.is_future)
    format_contact_name = staticmethod(booking_engine.format_contact_name)

    def is_valid_business_hour(self, weekday: int, hour: int, minute: int) -> bool:
        """Tells whether a booking may start at this time (inside a window, end inclusive, and not at lunch).

        Args:
            weekday: 0 = Sunday ... 6 = Saturday.
            hour: Hour, 0-23.
            minute: Minute, 0-59.
        """
        return self._hours.is_valid_business_hour(weekday, hour, minute)


class ConfiguredSlots(ConfiguredHours):
    """Slot rules of a calendar declared in ``calendars.yaml``: the shared opening hours."""

    def __init__(self, rules: Mapping[str, Any]) -> None:
        """Builds the rules.

        Args:
            rules: Merged ``default`` + calendar entry.
        """
        super().__init__("calendar", rules, default_lunch=DEFAULT_LUNCH)


class CalendarHours:
    """The opening hours of a calendar as ``agent_backend.ghl_scheduling`` reads them.

    Args:
        slots: The calendar's slot rules (``ConfiguredSlots`` or a legacy policy module).
    """

    def __init__(self, slots: Any) -> None:
        self._slots = slots

    def window(self, weekday: int, day: int) -> list[Window]:
        """The windows of a weekday (0 = Sunday ... 6 = Saturday); empty when closed."""
        if hasattr(self._slots, "day_windows"):
            return self._slots.day_windows(weekday)
        window = self._slots.day_window(weekday)
        return [window] if window else []

    def is_lunch(self, start: Any, end: Any) -> bool:
        """Whether a slot (business-time datetimes) overlaps the lunch break."""
        return self._slots.lunch_break(start.hour * 60 + start.minute, end.hour * 60 + end.minute)

    def is_holiday(self, year: int, month: int, day: int) -> bool:
        """Whether the date is a holiday in Colombia."""
        from .slot_engine import is_holiday

        return is_holiday(year, month, day)


@dataclass(frozen=True)
class CalendarContext:
    """Everything an endpoint needs to work with one calendar.

    Attributes:
        key: Upper-case calendar key, e.g. ``"FT"``.
        tool: Credentials, calendar ids and durations.
        booking: Booking rules (hours, agent name, email template).
        slots: Slot rules (windows, lunch break, closing hour).
    """

    key: str
    tool: ToolConfig
    booking: Any
    slots: Any


def resolve_calendar(
    settings: Any, calendar_type: str | None, config: Mapping[str, Any] | None = None
) -> CalendarContext | None:
    """Finds a calendar by the ``calendar_type`` a tool call sent.

    Args:
        settings: Plugin settings.
        calendar_type: Value from the request, any letter case. Empty means ``FT``.
        config: ``calendars.yaml`` contents; defaults to the file on disk.

    Returns:
        The calendar's context, or None when no such calendar is declared.
    """
    key = (calendar_type or "FT").strip().upper()
    tool = settings.calendars.get(key)
    if tool is None:
        return None
    if key in _BUILTIN_POLICIES:
        booking, slots = _BUILTIN_POLICIES[key]
        return CalendarContext(key, tool, booking, slots)

    cfg = load_calendars_config() if config is None else config
    rules = merged_rules(cfg, key)
    return CalendarContext(key, tool, ConfiguredBooking(key, rules), ConfiguredSlots(rules))


def unknown_calendar_message(settings: Any, calendar_type: str | None) -> str:
    """Builds the error for a calendar that is not declared (see ``agent_backend.calendar_rules``)."""
    return _unknown_calendar_message(settings, calendar_type)
