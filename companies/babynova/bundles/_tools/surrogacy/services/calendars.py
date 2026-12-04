"""Resolves a ``calendar_type`` request value to a calendar's credentials and rules.

A calendar exists when one of its variables is declared in the environment (see
``agent_backend.calendars``). ``FT`` uses the rules in ``services/booking.py`` and
``config/slots.yaml``; every other calendar gets its rules from ``config/calendars.yaml``.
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
from agent_backend.calendars import CalendarSettings
from agent_backend.opening_hours import Window  # noqa: F401  (re-exported)
from agent_backend.scheduling_schemas import Slot

from ..core.config import CALENDARS_PATH
from . import booking, slot_calculator

BUILTIN_RULES_KEY = "FT"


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
        EVENT_TITLE_PREFIX: Start of the event title, and of the e-mail subject.
        TITLE_SEPARATOR: Separator between title parts.
        EMAIL_SUBJECT_PREFIX: Start of the notification e-mail subject.
        EMAIL_TEMPLATE_NAME: Template of the team notification e-mail.
    """

    TITLE_SEPARATOR = booking.TITLE_SEPARATOR

    def __init__(self, key: str, rules: Mapping[str, Any]) -> None:
        """Builds the rules.

        Args:
            key: Calendar key; the default title prefix.
            rules: Merged ``default`` + calendar entry.
        """
        self.EVENT_TITLE_PREFIX: str = rules.get("event_title_prefix") or key
        self.EMAIL_SUBJECT_PREFIX: str = rules.get("email_subject_prefix") or self.EVENT_TITLE_PREFIX
        self.EMAIL_TEMPLATE_NAME: str = rules.get("email_template_name") or booking.EMAIL_TEMPLATE_NAME
        self._hours = ConfiguredHours(key, rules, holiday_fn=slot_calculator.is_holiday)

    # The date helpers do not depend on the calendar.
    parse_start_date = staticmethod(booking.parse_start_date)
    parse_duration_minutes = staticmethod(booking.parse_duration_minutes)
    compute_end_date = staticmethod(booking.compute_end_date)
    is_future = staticmethod(booking.is_future)
    format_contact_name = staticmethod(booking.format_contact_name)

    def is_valid_business_hour(self, weekday: int, hour: int, minute: int) -> bool:
        """Tells whether a booking may start at this time (inside a window, end inclusive, and not at lunch).

        Args:
            weekday: 0 = Sunday ... 6 = Saturday.
            hour: Hour, 0-23.
            minute: Minute, 0-59.
        """
        return self._hours.is_valid_business_hour(weekday, hour, minute)


class ConfiguredSlots(ConfiguredHours):
    """Slot rules of a calendar declared in ``calendars.yaml``: the shared opening hours plus the slot generator."""

    def __init__(self, key: str, rules: Mapping[str, Any]) -> None:
        """Builds the rules.

        Args:
            key: Calendar key, for error messages.
            rules: Merged ``default`` + calendar entry.
        """
        super().__init__(key, rules, holiday_fn=slot_calculator.is_holiday)

    def compute_available_slots(self, **kwargs: Any) -> list[Slot]:
        """Generates the bookable slots with this calendar's hours.

        Args:
            **kwargs: Same arguments as ``slot_calculator.compute_available_slots``
                (``now``, ``date_range_days``, ``duration_minutes``, ``interval_minutes``,
                ``user_tz``, ``busy_events``).

        Returns:
            The free slots.
        """
        return slot_calculator.compute_available_slots(
            window_fn=self.window, lunch_fn=self.is_lunch, **kwargs
        )


class FtHours:
    """Opening hours of the FT calendar: ``config/slots.yaml``."""

    window = staticmethod(slot_calculator.get_day_windows)
    is_lunch = staticmethod(slot_calculator.is_lunch_break)
    is_holiday = staticmethod(slot_calculator.is_holiday)


@dataclass(frozen=True)
class CalendarContext:
    """Everything an endpoint needs to work with one calendar.

    Attributes:
        key: Upper-case calendar key, e.g. ``"FT"``.
        tool: Credentials, ids and timings.
        booking: Booking rules (business hours, titles, e-mail template).
        slots: Slot rules; exposes ``compute_available_slots``.
        hours: Opening hours for the GHL tools: ``window``, ``is_lunch``, ``is_holiday``.
    """

    key: str
    tool: CalendarSettings
    booking: Any
    slots: Any
    hours: Any


def resolve_calendar(
    settings: Any, calendar_type: str | None, config: Mapping[str, Any] | None = None
) -> CalendarContext | None:
    """Finds a calendar by the ``calendar_type`` a tool call sent.

    Args:
        settings: Plugin settings.
        calendar_type: Value from the request, any letter case. Required: empty or None resolves to nothing.
        config: ``calendars.yaml`` contents; defaults to the file on disk.

    Returns:
        The calendar's context, or None when no such calendar is declared.
    """
    key = (calendar_type or "").strip().upper()
    tool = settings.calendars.get(key)
    if tool is None:
        return None
    if key == BUILTIN_RULES_KEY:
        return CalendarContext(key, tool, booking, slot_calculator, FtHours())

    cfg = load_calendars_config() if config is None else config
    rules = merged_rules(cfg, key)
    slots = ConfiguredSlots(key, rules)
    return CalendarContext(key, tool, ConfiguredBooking(key, rules), slots, slots)


def unknown_calendar_message(settings: Any, calendar_type: str | None) -> str:
    """Builds the error for a calendar that is not declared; an empty value is reported as missing."""
    return _unknown_calendar_message(settings, calendar_type, required=True)
