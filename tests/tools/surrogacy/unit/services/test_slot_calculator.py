import pytest
from surrogacy.services.slot_calculator import (
    as_windows,
    compute_processing_day_key,
    get_day_window_hours,
    get_day_windows,
    is_holiday,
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


def test_as_windows_accepts_none_one_window_or_a_list():
    """The hours of a day may be closed, one window or a list of windows."""
    assert as_windows(None) == []
    assert as_windows([7, 0, 12, 0]) == [(7, 0, 12, 0)]
    assert as_windows([[7, 0, 12, 0], [14, 0, 17, 0]]) == [(7, 0, 12, 0), (14, 0, 17, 0)]


def test_get_day_windows_of_a_single_window_day():
    """A day written as one window gives a list of one; the first-window helper keeps working."""
    assert get_day_windows(1, 10) == [get_day_window_hours(1, 10)]


