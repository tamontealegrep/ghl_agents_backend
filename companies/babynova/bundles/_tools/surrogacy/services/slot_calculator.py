"""
Reglas de negocio puras: ventanas horarias, festivos, anticipaciÃ³n mÃ­nima
y el cÃ¡lculo final de slots. No sabe nada de HTTP ni de Google.
"""

from datetime import datetime, timedelta

from agent_backend.scheduling_schemas import Slot
from agent_backend.slot_filters import conflicts_with_busy
from agent_backend.timezones import (
    add_days,
    build_business_instant,
    format_iso_with_offset,
    get_date_key_in_tz,
    get_weekday_in_tz,
)

from ..core.config import BUSINESS_TZ, load_slots_config


Window = tuple[int, int, int, int]


def as_windows(raw) -> list[Window]:
    """Normalize the hours of a day to a list of windows ``(start_hour, start_minute, end_hour, end_minute)``.

    Accepts ``None`` (closed), one window of four numbers, or a list of windows (a day with separate parts, for
    example a morning and an afternoon).
    """
    if not raw:
        return []
    items = list(raw)
    if all(isinstance(item, int) for item in items):
        return [tuple(items)]  # type: ignore[list-item]
    return [tuple(item) for item in items]  # type: ignore[misc]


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


def is_lunch_break(slot_start: datetime, slot_end: datetime) -> bool:
    """Indica si el slot se solapa con la franja de almuerzo configurada (un almuerzo sin duracion no excluye nada)."""
    config = load_slots_config().get("lunch_break", {})
    if not config:
        return False

    lunch_start = config.get("start_hour", 12) * 60
    lunch_end = config.get("end_hour", 13) * 60
    start_min = slot_start.hour * 60 + slot_start.minute
    end_min = slot_end.hour * 60 + slot_end.minute
    return lunch_start < lunch_end and start_min < lunch_end and end_min > lunch_start


def is_holiday(year: int, month: int, day: int) -> bool:
    """Indica si la fecha dada es festivo en Colombia."""
    holidays = load_slots_config().get("holidays", [])
    return f"{year:04d}-{month:02d}-{day:02d}" in holidays


def compute_processing_day_key(now_utc: datetime) -> str:
    """Clave 'YYYY-MM-DD' del dÃ­a hÃ¡bil siguiente a now_utc (salta fin de semana a lunes); referencia para la anticipaciÃ³n mÃ­nima."""
    d = add_days(now_utc, 1)
    dow = get_weekday_in_tz(d, BUSINESS_TZ)
    if dow == 0:  # domingo -> lunes
        d = add_days(d, 1)
    elif dow == 6:  # sÃ¡bado -> lunes
        d = add_days(d, 2)
    return get_date_key_in_tz(d, BUSINESS_TZ)


def valid_advance(slot_start_utc: datetime, processing_day_key: str) -> bool:
    """Indica si el slot cumple la anticipaciÃ³n mÃ­nima: su dÃ­a debe ser posterior al dÃ­a de procesamiento."""
    slot_day_key = get_date_key_in_tz(slot_start_utc, BUSINESS_TZ)
    return slot_day_key > processing_day_key


def get_candidate_days_list(start: datetime, end: datetime, window_fn=None) -> list[dict]:
    """Lista los dÃ­as entre start y end que tienen ventana de atenciÃ³n y no son festivo."""
    days = []
    start_key = get_date_key_in_tz(start, BUSINESS_TZ)
    end_key = get_date_key_in_tz(end, BUSINESS_TZ)
    sy, sm, sd = (int(x) for x in start_key.split("-"))
    ey, em, ed = (int(x) for x in end_key.split("-"))

    cursor = build_business_instant(sy, sm, sd, 12, 0, BUSINESS_TZ)
    end_cursor = build_business_instant(ey, em, ed, 12, 0, BUSINESS_TZ)

    while cursor <= end_cursor:
        key = get_date_key_in_tz(cursor, BUSINESS_TZ)
        y, m, d = (int(x) for x in key.split("-"))
        weekday = get_weekday_in_tz(cursor, BUSINESS_TZ)
        windows = as_windows((window_fn or get_day_windows)(weekday, d))
        if windows and not is_holiday(y, m, d):
            days.append({"year": y, "month": m, "day": d, "window": windows[0], "windows": windows})
        cursor = add_days(cursor, 1)

    return days


def compute_available_slots(
    now: datetime,
    date_range_days: int,
    duration_minutes: int,
    user_tz: str,
    busy_events: list[tuple[datetime, datetime]],
    window_fn=None,
    lunch_fn=None,
    interval_minutes: int = 0,
    pre_buffer_minutes: int = 0,
    post_buffer_minutes: int = 0,
    min_notice_minutes: int | None = None,
) -> list[Slot]:
    """Generates the bookable slots inside the opening windows.

    Excludes holidays, lunch breaks, slots that overlap an existing appointment or its
    buffers, and slots that do not meet the minimum notice.

    Args:
        now: Current time, timezone-aware.
        date_range_days: How many days ahead slots are offered.
        duration_minutes: Appointment length.
        user_tz: IANA timezone for the ``*_local`` fields.
        busy_events: Existing appointments as ``(start, end)`` pairs.
        window_fn: Opening windows per weekday (one window or a list of them); defaults to ``slots.yaml``.
        lunch_fn: Lunch-break test; defaults to ``slots.yaml``.
        interval_minutes: Minimum distance between slot starts; 0 or less means back to back.
        pre_buffer_minutes: Free time kept before each existing appointment.
        post_buffer_minutes: Free time kept after each existing appointment.
        min_notice_minutes: Minimum notice; None keeps the next-business-day rule.

    Returns:
        The free slots.
    """
    range_end = add_days(now, date_range_days)
    processing_day_key = compute_processing_day_key(now)
    candidate_days = get_candidate_days_list(now, range_end, window_fn)
    earliest = now + timedelta(minutes=min_notice_minutes) if min_notice_minutes is not None else None

    result_slots: list[Slot] = []
    step = max(duration_minutes, interval_minutes)

    for c in candidate_days:
        for sh, sm_, eh, em_ in c["windows"]:
            # Each window starts its own grid of slots (a day may have a morning and an afternoon window).
            day_open = build_business_instant(c["year"], c["month"], c["day"], sh, sm_, BUSINESS_TZ)
            day_close = build_business_instant(c["year"], c["month"], c["day"], eh, em_, BUSINESS_TZ)

            cursor = day_open
            while cursor + timedelta(minutes=duration_minutes) <= day_close:
                slot_start = cursor
                slot_end = slot_start + timedelta(minutes=duration_minutes)

                blocked = conflicts_with_busy(
                    slot_start, slot_end, busy_events, pre_buffer_minutes, post_buffer_minutes
                )
                lunch = (lunch_fn or is_lunch_break)(slot_start, slot_end)
                enough_notice = (
                    slot_start >= earliest
                    if earliest is not None
                    else valid_advance(slot_start, processing_day_key)
                )

                if not blocked and not lunch and enough_notice:
                    result_slots.append(
                        Slot(
                            start_co=format_iso_with_offset(slot_start, BUSINESS_TZ),
                            start_local=format_iso_with_offset(slot_start, user_tz),
                        )
                    )

                cursor = cursor + timedelta(minutes=step)

    return result_slots
