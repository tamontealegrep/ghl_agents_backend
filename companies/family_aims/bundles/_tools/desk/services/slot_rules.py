"""Rules that decide which GoHighLevel slots Family Aims accepts when it books or reschedules.

The availability tool is the shared one (``agent_backend.ghl_scheduling``, see ``api/v1/endpoints/ghl_scheduling.py``);
these helpers apply the same minimum-notice rule to a booking, with the schedule the shared module resolved
(the ``.env`` value, or the GHL calendar's when the variable is empty).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from agent_backend.ghl_scheduling import load_busy  # noqa: F401  (shared with every company)

from .slot_engine import compute_start_date


def earliest_start(now: datetime, schedule: Any) -> datetime:
    """Returns the first moment a slot may start.

    Args:
        now: Current time, timezone-aware.
        schedule: The resolved schedule of the calendar (``min_notice_minutes``; None means the company's own rule).

    Returns:
        ``now`` plus the calendar's minimum notice when it is set; otherwise the
        company's own rule (``slot_engine.compute_start_date``).
    """
    if schedule.min_notice_minutes is not None:
        return now + timedelta(minutes=schedule.min_notice_minutes)
    return compute_start_date(now)
