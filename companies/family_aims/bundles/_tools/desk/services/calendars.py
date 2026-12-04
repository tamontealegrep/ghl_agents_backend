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

import yaml

from ..core.config import CALENDARS_PATH, ToolConfig
from . import booking_ivf, booking_sur, slots_ivf, slots_sur

Window = tuple[int, int, int, int]


def as_windows(raw: Any) -> list[Window]:
    """The hours of a day as a list of windows: closed (empty), one ``[h, m, h, m]`` window, or a list of them."""
    if not raw:
        return []
    items = list(raw)
    if all(isinstance(item, int) for item in items):
        return [tuple(items)]  # type: ignore[list-item]
    return [tuple(item) for item in items]  # type: ignore[misc]

_BUILTIN_POLICIES = {"IVF": (booking_ivf, slots_ivf), "SUR": (booking_sur, slots_sur)}


@lru_cache
def load_calendars_config() -> dict[str, Any]:
    """Reads ``config/calendars.yaml``.

    Returns:
        The parsed file, or an empty default when the file is missing.
    """
    if not CALENDARS_PATH.exists():
        return {"default": {}, "calendars": {}}
    with open(CALENDARS_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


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
        self._hours: Mapping[int, Any] = rules.get("hours") or {}
        lunch = rules.get("lunch_break") or {}
        self._lunch = (lunch.get("start_hour", 12), lunch.get("end_hour", 13))

    def is_valid_business_hour(self, weekday: int, hour: int, minute: int) -> bool:
        """Tells whether a booking may start at this time.

        Args:
            weekday: 0 = Sunday ... 6 = Saturday.
            hour: Hour, 0-23.
            minute: Minute, 0-59.

        Returns:
            True when the weekday is open, the time is inside its window (the end
            is inclusive at minute 0) and the hour is not a lunch hour.
        """
        if self._lunch[0] <= hour < self._lunch[1]:
            return False
        # A day may have several windows (for example a morning and an afternoon one).
        return any(
            (start_h, start_m) <= (hour, minute) <= (end_h, end_m)
            for start_h, start_m, end_h, end_m in as_windows(self._hours.get(weekday))
        )


class ConfiguredSlots:
    """Slot rules of a calendar declared in ``calendars.yaml``."""

    def __init__(self, rules: Mapping[str, Any]) -> None:
        """Builds the rules.

        Args:
            rules: Merged ``default`` + calendar entry.
        """
        self._hours: Mapping[int, Any] = rules.get("hours") or {}
        lunch = rules.get("lunch_break") or {}
        self._lunch = (lunch.get("start_hour", 12), lunch.get("end_hour", 13))

    def day_windows(self, weekday: int) -> list[Window]:
        """Returns the opening windows of a weekday, in order.

        Args:
            weekday: 0 = Sunday ... 6 = Saturday.

        Returns:
            ``(start_hour, start_minute, end_hour, end_minute)`` of each window; empty when closed.
        """
        return as_windows(self._hours.get(weekday))

    def day_window(self, weekday: int) -> Window | None:
        """Returns the first opening window of a weekday, or None when closed (see ``day_windows``)."""
        windows = self.day_windows(weekday)
        return windows[0] if windows else None

    def lunch_break(self, start_min: int, end_min: int) -> bool:
        """Tells whether a slot overlaps the lunch break.

        Args:
            start_min: Slot start, in minutes since midnight.
            end_min: Slot end, in minutes since midnight.

        Returns:
            True when the slot must be excluded: it starts before the break ends and ends after it starts.
            A break without duration excludes nothing.
        """
        lunch_start, lunch_end = self._lunch[0] * 60, self._lunch[1] * 60
        return lunch_start < lunch_end and start_min < lunch_end and end_min > lunch_start

    def closing_hour(self, weekday: int) -> tuple[int, int]:
        """Returns the time the search range closes on a weekday.

        Args:
            weekday: 0 = Sunday ... 6 = Saturday.

        Returns:
            ``(hour, minute)`` of the window end; 17:00 when the day is closed.
        """
        windows = self.day_windows(weekday)
        return (windows[-1][2], windows[-1][3]) if windows else (17, 0)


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


def available_keys(settings: Any) -> list[str]:
    """Lists the calendar keys the deployment knows.

    Args:
        settings: Plugin settings.

    Returns:
        Upper-case keys.
    """
    return list(settings.calendars)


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
    entries = {str(k).upper(): v for k, v in (cfg.get("calendars") or {}).items()}
    rules = {**(cfg.get("default") or {}), **(entries.get(key) or {})}
    return CalendarContext(key, tool, ConfiguredBooking(key, rules), ConfiguredSlots(rules))


def unknown_calendar_message(settings: Any, calendar_type: str | None) -> str:
    """Builds the error for a calendar that is not declared.

    Args:
        settings: Plugin settings.
        calendar_type: The value the caller sent.

    Returns:
        A message that lists the valid keys.
    """
    return f"Unknown calendar_type '{calendar_type}'. Valid values: {', '.join(available_keys(settings))}"
