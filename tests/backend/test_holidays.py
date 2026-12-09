"""The holidays of Colombia and the opening-hours format are shared by every company."""

import pytest

from agent_backend.holidays import COLOMBIA_HOLIDAYS, is_holiday
from agent_backend.opening_hours import as_windows


def test_the_holidays_of_2026_and_2027_are_loaded():
    """18 holidays a year, all inside their year; Christmas and the Immaculate Conception are among them."""
    for year in ("2026", "2027"):
        mine = [d for d in COLOMBIA_HOLIDAYS if d.startswith(year)]
        assert len(mine) == 18, year
    assert len(COLOMBIA_HOLIDAYS) == 36 and all(d[:4] in ("2026", "2027") for d in COLOMBIA_HOLIDAYS)
    assert is_holiday(2026, 12, 8) and is_holiday(2026, 12, 25) and not is_holiday(2026, 12, 9)
    assert is_holiday(2027, 12, 8) and is_holiday(2027, 3, 26) and not is_holiday(2027, 3, 29)


def test_moved_holidays_fall_on_mondays():
    """The holidays the law moves to Monday (Emiliani) are Mondays; Holy Thursday and Friday are not moved."""
    from datetime import date

    moved = ["2026-08-17", "2026-11-16", "2027-01-11", "2027-05-10", "2027-05-31", "2027-06-07", "2027-07-05", "2027-08-16", "2027-10-18", "2027-11-15"]
    assert all(date.fromisoformat(d).isoweekday() == 1 for d in moved) and all(d in COLOMBIA_HOLIDAYS for d in moved)
    assert date.fromisoformat("2027-03-25").isoweekday() == 4 and "2027-03-25" in COLOMBIA_HOLIDAYS


def test_a_company_can_add_its_own_closing_days():
    """The extra days a company lists in its slots.yaml also close the calendar."""
    assert not is_holiday(2026, 12, 9)
    assert is_holiday(2026, 12, 9, extra=["2026-12-09"])


@pytest.mark.parametrize("module", ["surrogacy.services.slot_calculator", "desk.services.slot_engine"])
def test_both_companies_use_the_shared_list(module):
    """BabyNova and Family Aims read the same holidays, without keeping a copy in their own slots.yaml."""
    import importlib

    plugin = importlib.import_module(module)
    assert plugin.is_holiday(2026, 12, 8) and not plugin.is_holiday(2026, 12, 9)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, []),
        ([], []),
        ([7, 0, 12, 0], [(7, 0, 12, 0)]),
        ([[7, 0, 12, 0], [14, 0, 17, 0]], [(7, 0, 12, 0), (14, 0, 17, 0)]),
    ],
)
def test_opening_hours_are_closed_one_window_or_several(raw, expected):
    """A day is closed, one window or a list of windows, in the same way for every company."""
    assert as_windows(raw) == expected


def test_family_aims_also_closes_on_christmas_eve_and_new_years_eve():
    from pathlib import Path

    import yaml

    from agent_backend.holidays import is_holiday

    path = Path(__file__).resolve().parents[2] / "companies/family_aims/bundles/_tools/desk/config/slots.yaml"
    extra = yaml.safe_load(path.read_text(encoding="utf-8"))["holidays"]
    for year in (2026, 2027):
        for day in ((12, 24), (12, 25), (12, 31)):
            assert is_holiday(year, *day, extra=extra)
    assert not is_holiday(2026, 12, 24)  # the shared list stays untouched: BabyNova keeps working that day
