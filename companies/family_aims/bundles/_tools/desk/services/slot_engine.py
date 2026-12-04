"""Family Aims' own rules for when appointments may be offered: its closing days and the first day of a search.

Everything else about availability (opening windows, slot generation, buffers) is shared:
``agent_backend.ghl_scheduling`` and ``agent_backend.google_scheduling``.
"""

from datetime import datetime, timedelta

from agent_backend.holidays import is_holiday as is_colombian_holiday
from agent_backend.timezones import build_business_instant, get_date_in_tz, get_hour_in_tz, get_weekday_in_tz

from ..core.config import load_slots_config

BUSINESS_TZ = "America/Bogota"


def is_holiday(year: int, month: int, day: int) -> bool:
    """Whether the date is a holiday in Colombia (the shared list) or a closing day listed in ``slots.yaml``."""
    return is_colombian_holiday(year, month, day, load_slots_config().get("holidays", []))


def compute_start_date(now_utc: datetime) -> datetime:
    """First day of the search window, always at 07:00 Bogota.

    Notice rule: normally +2 days; Friday before 17:00 -> +3 (Monday); Friday from 17:00 -> +4 (Tuesday);
    Saturday -> +3 (Tuesday); Sunday -> +2 (Tuesday).
    """
    weekday = get_weekday_in_tz(now_utc, BUSINESS_TZ)
    hour = get_hour_in_tz(now_utc, BUSINESS_TZ)

    if weekday == 5:  # Friday
        offset = 3 if hour < 17 else 4
    elif weekday == 6:  # Saturday
        offset = 3
    else:  # Sunday and the rest
        offset = 2

    local_date = get_date_in_tz(now_utc, BUSINESS_TZ) + timedelta(days=offset)
    return build_business_instant(local_date.year, local_date.month, local_date.day, 7, 0, BUSINESS_TZ)
