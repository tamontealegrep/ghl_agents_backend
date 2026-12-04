"""Resolves a ``calendar_type`` request value to a calendar's credentials and rules.

A calendar exists when its id is declared in the environment (see ``core.config.discover_calendar_keys``). Every
calendar, FT included, gets its rules from ``config/calendars.yaml``. The shared parts (hours, error messages) are in
``agent_backend.calendar_rules``.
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
from agent_backend.calendar_rules import unknown_calendar_message as unknown_calendar_message

from ..core.config import CALENDARS_PATH, ToolConfig
from . import booking_engine


@lru_cache
def load_calendars_config() -> dict[str, Any]:
    """Reads ``config/calendars.yaml`` (an empty default when the file is missing)."""
    return load_rules_file(CALENDARS_PATH)


def _is_holiday(year: int, month: int, day: int) -> bool:
    """The company's closing days (resolved at call time so tests can replace them)."""
    from .slot_engine import is_holiday

    return is_holiday(year, month, day)


class ConfiguredBooking:
    """Booking rules of a calendar declared in ``calendars.yaml``.

    Attributes:
        AGENT_NAME: Name shown in the confirmation email.
        EVENT_SUMMARY_TAG: Tag in the event title, ``Family Aims (<tag>) and <name>``.
        EMAIL_TEMPLATE_PREFIX: Email template prefix, or ``None`` to send no email.
    """

    # The date helpers do not depend on the calendar.
    parse_start_date = staticmethod(booking_engine.parse_start_date)
    parse_duration_minutes = staticmethod(booking_engine.parse_duration_minutes)
    compute_end_date = staticmethod(booking_engine.compute_end_date)
    is_future = staticmethod(booking_engine.is_future)
    format_contact_name = staticmethod(booking_engine.format_contact_name)

    def __init__(self, key: str, rules: Mapping[str, Any], hours: ConfiguredHours) -> None:
        """Builds the rules.

        Args:
            key: Calendar key; the default event tag.
            rules: Merged ``default`` + calendar entry.
            hours: The calendar's opening hours.
        """
        self.AGENT_NAME: str = rules.get("agent_name") or "Family Aims"
        self.EVENT_SUMMARY_TAG: str = rules.get("event_summary_tag") or key
        self.EMAIL_TEMPLATE_PREFIX: str | None = rules.get("email_template_prefix")
        self._hours = hours

    def is_valid_business_hour(self, weekday: int, hour: int, minute: int) -> bool:
        """Whether a booking may start at this time (inside a window of its day, end inclusive)."""
        return self._hours.is_valid_business_hour(weekday, hour, minute)


@dataclass(frozen=True)
class CalendarContext:
    """Everything an endpoint needs to work with one calendar.

    Attributes:
        key: Upper-case calendar key, e.g. ``"FT"``.
        tool: Credentials, calendar ids and durations.
        booking: Booking rules (agent name, event tag, email template).
        hours: Opening hours: ``window``, ``is_holiday`` and ``is_valid_business_hour``.
    """

    key: str
    tool: ToolConfig
    booking: ConfiguredBooking
    hours: ConfiguredHours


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
    rules = merged_rules(load_calendars_config() if config is None else config, key)
    hours = ConfiguredHours(key, rules, holiday_fn=_is_holiday)
    return CalendarContext(key, tool, ConfiguredBooking(key, rules, hours), hours)
