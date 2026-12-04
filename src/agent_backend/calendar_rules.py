"""The rules every company's calendars share: how ``calendars.yaml`` is read and how opening hours behave.

A company keeps in its own plugin only what is really its own (event titles, e-mail templates, its first-day rule).
The hours, the lunch break, the holidays test and the messages about an unknown calendar are the same everywhere,
so they live here once.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from agent_backend.holidays import is_holiday as is_colombian_holiday
from agent_backend.opening_hours import Window, as_windows


@lru_cache
def load_rules_file(path: Path) -> dict[str, Any]:
    """Reads a company's ``calendars.yaml``.

    Args:
        path: Location of the file.

    Returns:
        The parsed file, or an empty default when the file is missing.
    """
    if not path.exists():
        return {"default": {}, "calendars": {}}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def merged_rules(config: Mapping[str, Any], key: str) -> dict[str, Any]:
    """The rules of one calendar: the ``default`` block with the calendar's own entry on top.

    Args:
        config: Contents of ``calendars.yaml``.
        key: Calendar key, any letter case.

    Returns:
        The merged rules; a field the calendar does not set comes from ``default``.
    """
    entries = {str(k).upper(): v for k, v in (config.get("calendars") or {}).items()}
    return {**(config.get("default") or {}), **(entries.get(key.upper()) or {})}


def available_keys(settings: Any) -> list[str]:
    """Lists the calendar keys the deployment knows (upper case)."""
    return list(settings.calendars)


def unknown_calendar_message(settings: Any, calendar_type: str | None, required: bool = False) -> str:
    """Builds the error for a calendar that is not declared.

    Args:
        settings: Plugin settings.
        calendar_type: The value the caller sent.
        required: When True an empty value is reported as missing instead of unknown.

    Returns:
        A message that lists the valid keys.
    """
    valid = ", ".join(available_keys(settings))
    if required and not (calendar_type or "").strip():
        return f"calendar_type is required. Valid values: {valid}"
    return f"Unknown calendar_type '{calendar_type}'. Valid values: {valid}"


def _checked_hours(key: str, raw: Mapping[Any, Any] | None) -> dict[int, list[Window]]:
    """Validates the ``hours`` mapping of a configured calendar.

    Args:
        key: Calendar key, for error messages.
        raw: Weekday number to a window or a list of windows (see ``as_windows``).

    Returns:
        Weekday number to its list of windows.

    Raises:
        ValueError: An entry is not made of ``[start_hour, start_minute, end_hour, end_minute]`` windows.
    """
    hours: dict[int, list[Window]] = {}
    for weekday, entry in (raw or {}).items():
        try:
            windows = [] if isinstance(entry, Mapping) else as_windows(entry)
            ok = bool(windows) and all(len(w) == 4 and all(isinstance(n, int) for n in w) for w in windows)
        except TypeError:
            ok = False
        if not ok:
            raise ValueError(
                f"calendars.yaml: hours for {key}, weekday {weekday} must be [start_h, start_m, end_h, end_m]"
            )
        hours[int(weekday)] = windows
    return hours


class ConfiguredHours:
    """Opening hours of a calendar declared in ``calendars.yaml``: windows, lunch break and holidays.

    A day can have several windows (a morning and an afternoon one). It is the object ``agent_backend.ghl_scheduling``
    reads as ``hours`` (``window``, ``is_lunch``, ``is_holiday``).
    """

    def __init__(
        self,
        key: str,
        rules: Mapping[str, Any],
        default_lunch: tuple[int, int] | None = None,
        holiday_fn: Callable[[int, int, int], bool] = is_colombian_holiday,
    ) -> None:
        """Builds the hours.

        Args:
            key: Calendar key, for error messages.
            rules: Merged ``default`` + calendar entry.
            default_lunch: Lunch break ``(start_hour, end_hour)`` used when the rules do not declare one;
                ``None`` means no lunch break. A ``lunch_break`` block missing its hours uses 12 and 13.
            holiday_fn: ``(year, month, day) -> bool``; the company's own list of closing days.
        """
        self._hours = _checked_hours(key, rules.get("hours"))
        lunch = rules.get("lunch_break")
        self._lunch = (lunch.get("start_hour", 12), lunch.get("end_hour", 13)) if lunch else default_lunch
        self._holiday_fn = holiday_fn

    def day_windows(self, weekday: int) -> list[Window]:
        """The opening windows of a weekday (0 = Sunday ... 6 = Saturday), in order; empty when closed."""
        return list(self._hours.get(weekday, []))

    def day_window(self, weekday: int) -> Window | None:
        """The first opening window of a weekday, or None when closed."""
        windows = self.day_windows(weekday)
        return windows[0] if windows else None

    def window(self, weekday: int, day: int) -> list[Window]:
        """The windows of a weekday for ``ghl_scheduling``; ``day`` is unused (no per-week rules)."""
        return self.day_windows(weekday)

    def closing_hour(self, weekday: int) -> tuple[int, int]:
        """The ``(hour, minute)`` the last window of a weekday ends; 17:00 when the day is closed."""
        windows = self.day_windows(weekday)
        return (windows[-1][2], windows[-1][3]) if windows else (17, 0)

    def lunch_break(self, start_min: int, end_min: int) -> bool:
        """Whether a slot, in minutes since midnight, overlaps the lunch break (a break without duration excludes nothing)."""
        if self._lunch is None:
            return False
        lunch_start, lunch_end = self._lunch[0] * 60, self._lunch[1] * 60
        return lunch_start < lunch_end and start_min < lunch_end and end_min > lunch_start

    def is_lunch(self, start: datetime, end: datetime) -> bool:
        """Whether a slot (business-time datetimes) overlaps the lunch break."""
        return self.lunch_break(start.hour * 60 + start.minute, end.hour * 60 + end.minute)

    def is_holiday(self, year: int, month: int, day: int) -> bool:
        """Whether nobody is offered an appointment on this date."""
        return self._holiday_fn(year, month, day)

    def is_valid_business_hour(self, weekday: int, hour: int, minute: int) -> bool:
        """Whether a booking may start at this time: inside a window (end inclusive) and not in the lunch hours."""
        if self._lunch is not None and self._lunch[0] <= hour < self._lunch[1]:
            return False
        return any((sh, sm) <= (hour, minute) <= (eh, em) for sh, sm, eh, em in self.day_windows(weekday))
