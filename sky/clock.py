"""How times and days are written: 3:40 PM or 15:40, whichever the user has set in Windows."""
from __future__ import annotations

import ctypes
import sys
from datetime import date, datetime
from functools import cache

_SHORT_TIME = 0x79          # LOCALE_SSHORTTIME, a pattern like "h:mm tt" or "HH:mm"


@cache
def counts_to_24() -> bool:
    if sys.platform != "win32":
        return False
    found = ctypes.create_unicode_buffer(80)
    return bool(ctypes.WinDLL("kernel32").GetLocaleInfoEx(None, _SHORT_TIME, found, 80)) and "H" in found.value


def time_of(at: datetime) -> str:
    if counts_to_24():
        return f"{at.hour}:{at.minute:02}"
    return f"{at.hour % 12 or 12}:{at.minute:02} {'AM' if at.hour < 12 else 'PM'}"


def day_of(day: date, today: date | None = None) -> str:
    """ "Today", "Yesterday", "Tomorrow", or "Friday, December 25"."""
    ahead = (day - (today or date.today())).days
    return {0: "Today", -1: "Yesterday", 1: "Tomorrow"}.get(ahead) or f"{day:%A}, {day:%B} {day.day}" + (f" {day.year}" if abs(ahead) > 300 else "")
