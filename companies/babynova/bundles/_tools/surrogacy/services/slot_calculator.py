"""BabyNova's own rules: the opening windows of its FT calendar (slots.yaml), its closing days and the notice rule."""

from datetime import datetime

from agent_backend.holidays import is_holiday as is_colombian_holiday
from agent_backend.opening_hours import Window, as_windows
from agent_backend.timezones import (
    add_days,
    get_date_key_in_tz,
    get_weekday_in_tz,
)

from ..core.config import BUSINESS_TZ, load_slots_config


def get_day_windows(weekday: int, day: int) -> list[Window]:
    """Opening windows of that weekday, in order; an empty list when closed.

    In ``slots.yaml`` a day is one window ``[h, m, h, m]``, a list of windows, or a dictionary with ``weeks`` (the
    weeks of the month it applies to: 1 = days 1 to 7) and ``window`` or ``windows``.
    """
    entry = load_slots_config().get("windows", {}).get(weekday)
    if not entry:
        return []

    # Flexible configuration (mostly Saturdays)
    if isinstance(entry, dict):
        # Occurrence of the weekday in the month: 1st, 2nd, 3rd, 4th or 5th
        nth_week = (day - 1) // 7 + 1
        if nth_week not in entry.get("weeks", []):
            return []
        return as_windows(entry.get("windows") or entry.get("window"))

    return as_windows(entry)


def get_day_window_hours(weekday: int, day: int) -> Window | None:
    """First opening window of the day (start_hour, start_minute, end_hour, end_minute), or None when closed."""
    windows = get_day_windows(weekday, day)
    return windows[0] if windows else None


def is_holiday(year: int, month: int, day: int) -> bool:
    """Whether the date is a holiday in Colombia (the shared list) or a closing day listed in ``slots.yaml``."""
    return is_colombian_holiday(year, month, day, load_slots_config().get("holidays", []))


def compute_processing_day_key(now_utc: datetime) -> str:
    """Clave 'YYYY-MM-DD' del dÃ­a hÃ¡bil siguiente a now_utc (salta fin de semana a lunes); referencia para la anticipaciÃ³n mÃ­nima."""
    d = add_days(now_utc, 1)
    dow = get_weekday_in_tz(d, BUSINESS_TZ)
    if dow == 0:  # domingo -> lunes
        d = add_days(d, 1)
    elif dow == 6:  # sÃ¡bado -> lunes
        d = add_days(d, 2)
    return get_date_key_in_tz(d, BUSINESS_TZ)
