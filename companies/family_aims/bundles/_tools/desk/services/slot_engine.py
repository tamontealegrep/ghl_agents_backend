"""
Motor de cÃ¡lculo de slots compartido por available-slots-ivf y available-slots-sur.
Port de la lÃ³gica comÃºn a los dos nodos de cÃ³digo de GHL: "code_01" (rango de
fechas de bÃºsqueda, con la regla de anticipaciÃ³n mÃ­nima) y el nÃºcleo de
"code_02" (generaciÃ³n y formato de slots). Lo que cada tool aporta por su
cuenta (ventana horaria por dÃ­a, franja de almuerzo, hora de cierre del
Ãºltimo dÃ­a) se le pasa como funciones â€” ver services/slots_ivf.py y
services/slots_sur.py.

No sabe nada de HTTP ni de Google. La salida usa el mismo formato que
tools.surrogacy/services/slot_calculator.py (start_co/end_co en
hora BogotÃ¡, start_local/end_local en la zona pedida, ISO 8601 con offset â€”
unificado a pedido del owner, 2026-08-27, en vez de las horas legibles en
espaÃ±ol que tenÃ­a antes esta herramienta).
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta

from agent_backend.holidays import is_holiday as is_colombian_holiday
from agent_backend.timezones import (
    build_business_instant,
    format_iso_with_offset,
    get_date_in_tz,
    get_hour_in_tz,
    get_weekday_in_tz,
)

from ..core.config import load_slots_config
from ..schemas.slots import Slot

BUSINESS_TZ = "America/Bogota"

DayWindowFn = Callable[[int], tuple[int, int, int, int] | None]
LunchBreakFn = Callable[[int, int], bool]
ClosingHourFn = Callable[[int], tuple[int, int]]


def is_holiday(year: int, month: int, day: int) -> bool:
    """Whether the date is a holiday in Colombia (the shared list) or a closing day listed in ``slots.yaml``."""
    return is_colombian_holiday(year, month, day, load_slots_config().get("holidays", []))


def _weekday_of_date(d: date) -> int:
    instant = build_business_instant(d.year, d.month, d.day, 12, 0, BUSINESS_TZ)
    return get_weekday_in_tz(instant, BUSINESS_TZ)


def compute_start_date(now_utc: datetime) -> datetime:
    """Port de code_01: primer dÃ­a de la ventana de bÃºsqueda, siempre a las 07:00 BogotÃ¡.

    Regla de anticipaciÃ³n: normalmente +2 dÃ­as; viernes antes de las 17:00 -> +3
    (lunes); viernes desde las 17:00 -> +4 (martes); sÃ¡bado -> +3 (martes);
    domingo -> +2 (martes).
    """
    weekday = get_weekday_in_tz(now_utc, BUSINESS_TZ)
    hour = get_hour_in_tz(now_utc, BUSINESS_TZ)

    if weekday == 5:  # Viernes
        offset = 3 if hour < 17 else 4
    elif weekday == 6:  # Sabado
        offset = 3
    elif weekday == 0:  # Domingo
        offset = 2
    else:
        offset = 2

    local_date = get_date_in_tz(now_utc, BUSINESS_TZ) + timedelta(days=offset)
    return build_business_instant(local_date.year, local_date.month, local_date.day, 7, 0, BUSINESS_TZ)


def compute_end_date(start_date: datetime, date_range_days: int, closing_hour_fn: ClosingHourFn) -> datetime:
    """Port de code_01: Ãºltimo dÃ­a de la ventana, date_range_days dÃ­as despuÃ©s de
    start_date, retrocedido a viernes si cae en fin de semana. La hora de
    cierre depende del dÃ­a de la semana final (closing_hour_fn), distinta
    por tool. En el JS original date_range_days venÃ­a fijo en 14; aquÃ­ es
    configurable (FA_DATE_RANGE_DAYS_<CLAVE> en .env)."""
    to_date = start_date.date() + timedelta(days=date_range_days)
    weekday = _weekday_of_date(to_date)

    if weekday == 6:  # Sabado -> viernes
        to_date -= timedelta(days=1)
        weekday = 5
    elif weekday == 0:  # Domingo -> viernes
        to_date -= timedelta(days=2)
        weekday = 5

    hour, minute = closing_hour_fn(weekday)
    return build_business_instant(to_date.year, to_date.month, to_date.day, hour, minute, BUSINESS_TZ)


def _format_slot(slot_start: datetime, user_tz: str) -> Slot:
    return Slot(
        start_co=format_iso_with_offset(slot_start, BUSINESS_TZ),
        start_local=format_iso_with_offset(slot_start, user_tz),
    )


def compute_available_slots(
    start_date: datetime,
    end_date: datetime,
    now_utc: datetime,
    duration_minutes: int,
    interval_minutes: int,
    min_advance_minutes: int,
    user_tz: str,
    busy_events: list[tuple[datetime, datetime]],
    day_window_fn: DayWindowFn,
    lunch_break_fn: LunchBreakFn,
) -> list[Slot]:
    """Port del nÃºcleo de code_02: genera los slots dentro de [start_date, end_date],
    excluyendo festivos, la franja de almuerzo, eventos ocupados y los que no
    cumplen la anticipaciÃ³n mÃ­nima (min_advance_minutes desde ahora)."""
    min_advance_instant = now_utc + timedelta(minutes=min_advance_minutes)

    candidate_days = []
    cursor_date = start_date.date()
    end_date_only = end_date.date()
    while cursor_date <= end_date_only:
        weekday = _weekday_of_date(cursor_date)
        window = day_window_fn(weekday)
        if window and not is_holiday(cursor_date.year, cursor_date.month, cursor_date.day):
            candidate_days.append((cursor_date, window))
        cursor_date += timedelta(days=1)

    result: list[Slot] = []
    for day, (h1, m1, h2, m2) in candidate_days:
        day_open = build_business_instant(day.year, day.month, day.day, h1, m1, BUSINESS_TZ)
        day_close = build_business_instant(day.year, day.month, day.day, h2, m2, BUSINESS_TZ)

        cursor = day_open
        while cursor + timedelta(minutes=duration_minutes) <= day_close:
            slot_start = cursor
            slot_end = slot_start + timedelta(minutes=duration_minutes)
            start_min = slot_start.hour * 60 + slot_start.minute
            end_min = slot_end.hour * 60 + slot_end.minute

            if not lunch_break_fn(start_min, end_min):
                overlaps = any(
                    slot_start < ev_end and slot_end > ev_start for ev_start, ev_end in busy_events
                )
                if not overlaps and slot_start >= min_advance_instant:
                    result.append(_format_slot(slot_start, user_tz))

            cursor = cursor + timedelta(minutes=interval_minutes)

    return result
