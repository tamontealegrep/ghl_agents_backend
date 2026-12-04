"""How the opening hours of a day are written, shared by every company.

A weekday is closed (``None``), one window ``[start_hour, start_minute, end_hour, end_minute]``, or a list of windows
(for example a morning and an afternoon one). ``as_windows`` turns any of them into a list of window tuples.
"""

from typing import Any

Window = tuple[int, int, int, int]
"""``(start_hour, start_minute, end_hour, end_minute)``, in the business time zone."""


def as_windows(raw: Any) -> list[Window]:
    """The windows of a day as a list: empty when closed, one window, or the several that were written.

    Args:
        raw: ``None``/empty (closed), ``[h, m, h, m]`` or a list of such lists.

    Returns:
        The windows, in the order written.
    """
    if not raw:
        return []
    items = list(raw)
    if all(isinstance(item, int) for item in items):
        return [tuple(items)]  # type: ignore[list-item]
    return [tuple(item) for item in items]  # type: ignore[misc]
