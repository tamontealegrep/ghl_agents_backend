import pytest
from surrogacy.services.slot_calculator import (
    compute_available_slots,
    compute_processing_day_key,
    get_candidate_days_list,
    as_windows,
    get_day_window_hours,
    get_day_windows,
    is_holiday,
    valid_advance,
)

from agent_backend.timezones import build_business_instant

BOGOTA = "America/Bogota"


# ---------------------------------------------------------------------------
# get_day_window_hours
# ---------------------------------------------------------------------------


def test_window_monday():
    """Monday's window is 07:00 to 12:00."""
    assert get_day_window_hours(1, 10) == (7, 0, 12, 0)


def test_window_tuesday_has_a_morning_and_an_afternoon():
    """Tuesday is open 07:00 to 12:00 and 14:00 to 17:00 (last appointments 11:40 and 16:40)."""
    assert get_day_windows(2, 10) == [(7, 0, 12, 0), (14, 0, 17, 0)]


def test_window_thursday():
    """Thursday's window is 07:00 to 12:00."""
    assert get_day_window_hours(4, 10) == (7, 0, 12, 0)


def test_window_friday():
    """Friday's window is 13:00 to 18:00: with 20-minute slots the last appointment is at 17:40."""
    assert get_day_window_hours(5, 10) == (13, 0, 18, 0)


def test_window_first_saturday():
    """The first Saturday of the month is open 07:00 to 12:00."""
    assert get_day_window_hours(6, 7) == (7, 0, 12, 0)


def test_window_later_saturday_closed():
    """Later Saturdays are closed."""
    assert get_day_window_hours(6, 8) is None


@pytest.mark.parametrize("weekday", [0, 3])
def test_window_other_days_closed(weekday):
    """Sunday and Wednesday are closed."""
    assert get_day_window_hours(weekday, 15) is None


# ---------------------------------------------------------------------------
# is_holiday
# ---------------------------------------------------------------------------


def test_is_holiday_known_date():
    """A known holiday is detected."""
    assert is_holiday(2026, 1, 1) is True


def test_is_holiday_regular_date():
    """A regular date is not a holiday."""
    assert is_holiday(2026, 8, 26) is False


# ---------------------------------------------------------------------------
# compute_processing_day_key
# ---------------------------------------------------------------------------


def test_processing_day_weekday():
    # Miercoles 2026-08-26 -> siguiente dia es jueves, sin salto
    """On a weekday the processing day is the next one."""
    now = build_business_instant(2026, 8, 26, 12, 0, BOGOTA)
    assert compute_processing_day_key(now) == "2026-08-27"


def test_processing_day_saturday():
    # Viernes 2026-08-28 -> siguiente dia es sabado -> salta a lunes
    """From a Saturday the processing day is Monday."""
    now = build_business_instant(2026, 8, 28, 12, 0, BOGOTA)
    assert compute_processing_day_key(now) == "2026-08-31"


def test_processing_day_sunday():
    # Sabado 2026-08-29 -> siguiente dia es domingo -> salta a lunes
    """From a Sunday the processing day is Monday."""
    now = build_business_instant(2026, 8, 29, 12, 0, BOGOTA)
    assert compute_processing_day_key(now) == "2026-08-31"


# ---------------------------------------------------------------------------
# valid_advance
# ---------------------------------------------------------------------------


def test_advance_valid_after_processing_day():
    """A slot after the processing day is valid."""
    slot_start = build_business_instant(2026, 8, 28, 7, 0, BOGOTA)
    assert valid_advance(slot_start, "2026-08-27") is True


def test_advance_invalid_on_processing_day():
    """A slot on the processing day is not valid."""
    slot_start = build_business_instant(2026, 8, 27, 7, 0, BOGOTA)
    assert valid_advance(slot_start, "2026-08-27") is False


def test_advance_invalid_before_processing_day():
    """A slot before the processing day is not valid."""
    slot_start = build_business_instant(2026, 8, 26, 7, 0, BOGOTA)
    assert valid_advance(slot_start, "2026-08-27") is False


# ---------------------------------------------------------------------------
# get_candidate_days_list
# ---------------------------------------------------------------------------


def test_candidate_days_business_only():
    """Candidate days include only business days that have a window."""
    start = build_business_instant(2026, 8, 24, 0, 0, BOGOTA)  # Lunes
    end = build_business_instant(2026, 8, 30, 23, 59, BOGOTA)  # Domingo
    days = get_candidate_days_list(start, end)
    assert [d["day"] for d in days] == [24, 25, 27, 28]  # Lunes, Martes, Jueves, Viernes


def test_candidate_days_exclude_holiday():
    # 2026-08-17 es lunes y tambien festivo en COLOMBIA_HOLIDAYS
    """Holidays are excluded from candidate days."""
    start = build_business_instant(2026, 8, 17, 0, 0, BOGOTA)
    end = build_business_instant(2026, 8, 17, 23, 59, BOGOTA)
    assert get_candidate_days_list(start, end) == []


def test_candidate_days_first_saturday():
    """The first Saturday of the month is a candidate day."""
    start = build_business_instant(2026, 8, 1, 0, 0, BOGOTA)  # Sabado, dia 1
    end = build_business_instant(2026, 8, 1, 23, 59, BOGOTA)
    days = get_candidate_days_list(start, end)
    assert days == [{"year": 2026, "month": 8, "day": 1, "window": (7, 0, 12, 0), "windows": [(7, 0, 12, 0)]}]


# ---------------------------------------------------------------------------
# compute_available_slots
# ---------------------------------------------------------------------------


def _compute(**overrides):
    now = overrides.pop("now", build_business_instant(2026, 8, 20, 6, 0, BOGOTA))  # Jueves
    kwargs = dict(now=now, date_range_days=4, duration_minutes=30, user_tz=BOGOTA, busy_events=[])
    kwargs.update(overrides)
    return compute_available_slots(**kwargs)


def test_slots_single_monday():
    """A free Monday window gives 8 slots."""
    slots = _compute(interval_minutes=35)
    assert len(slots) == 8
    assert slots[0].start_co == "2026-08-24T07:00:00-05:00"
    assert slots[-1].start_co == "2026-08-24T11:05:00-05:00"


def test_slots_interval_zero_back_to_back():
    """An interval of 0 gives back-to-back slots."""
    slots = _compute()
    assert len(slots) == 10
    assert [s.start_co[11:16] for s in slots[:3]] == ["07:00", "07:30", "08:00"]


def test_slots_post_buffer():
    """The post buffer keeps time after an existing appointment."""
    busy = [
        (
            build_business_instant(2026, 8, 24, 8, 0, BOGOTA),
            build_business_instant(2026, 8, 24, 8, 30, BOGOTA),
        )
    ]
    plain = [s.start_co[11:16] for s in _compute(busy_events=busy)]
    buffered = [s.start_co[11:16] for s in _compute(busy_events=busy, post_buffer_minutes=10)]
    assert "08:30" in plain
    assert "08:30" not in buffered and "09:00" in buffered


def test_slots_pre_buffer():
    """The pre buffer keeps time before an existing appointment."""
    busy = [
        (
            build_business_instant(2026, 8, 24, 9, 0, BOGOTA),
            build_business_instant(2026, 8, 24, 9, 30, BOGOTA),
        )
    ]
    plain = [s.start_co[11:16] for s in _compute(busy_events=busy)]
    buffered = [s.start_co[11:16] for s in _compute(busy_events=busy, pre_buffer_minutes=10)]
    assert "08:30" in plain
    assert "08:30" not in buffered and "08:00" in buffered


def test_slots_exclude_busy_event():
    """A slot overlapping a busy event is excluded."""
    busy = [
        (build_business_instant(2026, 8, 24, 8, 6, BOGOTA), build_business_instant(2026, 8, 24, 8, 8, BOGOTA))
    ]
    starts = [s.start_co for s in _compute(busy_events=busy)]
    assert "2026-08-24T08:00:00-05:00" not in starts
    assert len(starts) == 9


def test_slots_min_notice_replaces_next_day_rule():
    """Minimum notice replaces the next-business-day rule."""
    now = build_business_instant(2026, 8, 23, 20, 0, BOGOTA)  # domingo noche
    default = _compute(now=now, date_range_days=3)
    with_notice = _compute(now=now, date_range_days=3, min_notice_minutes=11 * 60)  # lunes 07:00 ya cumple
    assert default == [] or default[0].start_co[:10] != "2026-08-24"
    assert with_notice[0].start_co == "2026-08-24T07:00:00-05:00"
    stricter = _compute(now=now, date_range_days=3, min_notice_minutes=13 * 60)  # lunes 07:00 ya no
    assert all(s.start_co[:10] != "2026-08-24" or s.start_co[11:16] >= "09:00" for s in stricter)


def test_slots_local_start_uses_user_timezone():
    """Each slot's local start reflects the user's timezone."""
    slots = _compute(user_tz="America/New_York")
    assert slots[0].start_local == "2026-08-24T08:00:00-04:00"


def test_slots_empty_without_candidate_days():
    """No candidate days in the range gives no slots."""
    assert _compute(date_range_days=0) == []


# ---------------------------------------------------------------------------
# a day with several windows (morning and afternoon)
# ---------------------------------------------------------------------------


def test_as_windows_accepts_none_one_window_or_a_list():
    """The hours of a day may be closed, one window or a list of windows."""
    assert as_windows(None) == []
    assert as_windows([7, 0, 12, 0]) == [(7, 0, 12, 0)]
    assert as_windows([[7, 0, 12, 0], [14, 0, 17, 0]]) == [(7, 0, 12, 0), (14, 0, 17, 0)]


def test_get_day_windows_of_a_single_window_day():
    """A day written as one window gives a list of one; the first-window helper keeps working."""
    assert get_day_windows(1, 10) == [get_day_window_hours(1, 10)]


def test_a_day_with_two_windows_offers_both_and_nothing_in_between():
    """Tuesday 7:00-12:00 and 14:00-17:00 with 20-minute slots: the last starts are 11:40 and 16:40, none at lunch."""
    two = [(7, 0, 12, 0), (14, 0, 17, 0)]
    now = build_business_instant(2026, 8, 17, 6, 0, BOGOTA)  # a Monday
    slots = compute_available_slots(
        now=now,
        date_range_days=2,
        duration_minutes=20,
        user_tz=BOGOTA,
        busy_events=[],
        window_fn=lambda weekday, day: two if weekday == 2 else None,
        lunch_fn=lambda start, end: False,
        min_notice_minutes=0,
        interval_minutes=20,
    )
    times = [slot.start_co[11:16] for slot in slots if slot.start_co.startswith("2026-08-18")]
    assert times[0] == "07:00" and "11:40" in times and "12:00" not in times and "13:40" not in times
    assert "14:00" in times and times[-1] == "16:40"
    assert len(times) == 15 + 9
