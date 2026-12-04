from desk.services.slot_engine import compute_start_date, is_holiday

from agent_backend.timezones import build_business_instant

BOGOTA = "America/Bogota"


# ---------------------------------------------------------------------------
# compute_start_date — regla de anticipacion (code_01)
# ---------------------------------------------------------------------------


def test_start_date_weekday_adds_two_days():
    # Miercoles 2026-08-26 -> Viernes 2026-08-28
    """A weekday start date is two days ahead."""
    now = build_business_instant(2026, 8, 26, 10, 0, BOGOTA)
    assert compute_start_date(now).isoformat() == "2026-08-28T07:00:00-05:00"


def test_start_date_friday_before_5pm():
    """A Friday before 5 pm starts on Monday."""
    now = build_business_instant(2026, 8, 28, 10, 0, BOGOTA)  # Viernes, antes de 17h
    assert compute_start_date(now).isoformat() == "2026-08-31T07:00:00-05:00"


def test_start_date_friday_after_5pm():
    """A Friday after 5 pm starts on Tuesday."""
    now = build_business_instant(2026, 8, 28, 18, 0, BOGOTA)  # Viernes, 18h
    assert compute_start_date(now).isoformat() == "2026-09-01T07:00:00-05:00"


def test_start_date_saturday():
    """A Saturday starts on Tuesday."""
    now = build_business_instant(2026, 8, 29, 10, 0, BOGOTA)
    assert compute_start_date(now).isoformat() == "2026-09-01T07:00:00-05:00"


def test_start_date_sunday():
    """A Sunday starts on Tuesday."""
    now = build_business_instant(2026, 8, 30, 10, 0, BOGOTA)
    assert compute_start_date(now).isoformat() == "2026-09-01T07:00:00-05:00"


# ---------------------------------------------------------------------------
# compute_end_date — date_range_days dias despues, retrocede a viernes si cae fin de semana
# ---------------------------------------------------------------------------


def test_is_holiday_known_date():
    """A known holiday is detected."""
    assert is_holiday(2026, 1, 1) is True


def test_is_holiday_regular_date():
    """A regular date is not a holiday."""
    assert is_holiday(2026, 8, 26) is False


# ---------------------------------------------------------------------------
# compute_available_slots — un solo dia (viernes), politica IVF, sin ocupados
# ---------------------------------------------------------------------------
