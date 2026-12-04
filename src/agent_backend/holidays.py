"""The holidays of Colombia, shared by every company that offers appointments there.

A holiday is a day nobody is offered an appointment. The list is kept here once: when a year is added, every
company has it. A company that closes on other days too lists them in the ``holidays`` key of its own
``slots.yaml`` and passes them as ``extra``.
"""

from collections.abc import Iterable

COLOMBIA_HOLIDAYS = frozenset(
    {
        "2026-01-01",
        "2026-01-12",
        "2026-03-23",
        "2026-04-02",
        "2026-04-03",
        "2026-05-01",
        "2026-05-18",
        "2026-06-08",
        "2026-06-15",
        "2026-06-29",
        "2026-07-20",
        "2026-08-07",
        "2026-08-17",
        "2026-10-12",
        "2026-11-02",
        "2026-11-16",
        "2026-12-08",
        "2026-12-25",
        "2027-01-01",
        "2027-01-11",
        "2027-03-22",
        "2027-03-25",
        "2027-03-26",
        "2027-05-01",
        "2027-05-10",
        "2027-05-31",
        "2027-06-07",
        "2027-07-05",
        "2027-07-20",
        "2027-08-07",
        "2027-08-16",
        "2027-10-18",
        "2027-11-01",
        "2027-11-15",
        "2027-12-08",
        "2027-12-25",
    }
)
"""Colombian holidays as ``YYYY-MM-DD``. 2026 and 2027 are loaded: add 2028 before it starts."""


def is_holiday(year: int, month: int, day: int, extra: Iterable[str] = ()) -> bool:
    """Whether a date is a holiday in Colombia (or one of the ``extra`` closing days of the company).

    Args:
        year: Four-digit year.
        month: Month, 1 to 12.
        day: Day of the month.
        extra: Additional closing days of the company, as ``YYYY-MM-DD``.

    Returns:
        True when nobody is offered an appointment that day.
    """
    key = f"{year:04d}-{month:02d}-{day:02d}"
    return key in COLOMBIA_HOLIDAYS or key in set(extra)
