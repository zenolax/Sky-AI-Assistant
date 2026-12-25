"""A PC that sleeps can't ring. This has Windows wake it in time, where the power settings allow that, and turns the screen on."""
from __future__ import annotations

import ctypes
import logging
import time

from .win32 import kernel32

log = logging.getLogger("sky.awake")
BEFORE = 5                          # seconds, because it takes a moment to get up
SYSTEM, DISPLAY = 0x1, 0x2          # what mustn't go to sleep just now
_timer = None


def wake_at(when: float) -> bool:
    """Be awake at that time, in seconds since 1970. 0 takes it back."""
    global _timer
    _timer = _timer or kernel32.CreateWaitableTimerW(None, True, None)
    if not _timer:
        return False
    kernel32.CancelWaitableTimer(_timer)
    if when <= time.time() + BEFORE:
        return False
    due = ctypes.c_int64(int((when - BEFORE + 11644473600) * 10_000_000))       # Windows counts from 1601
    done = bool(kernel32.SetWaitableTimer(_timer, ctypes.byref(due), 0, None, None, True))
    if not done:
        log.info("this PC can't be woken up")
    return done


def stay_awake() -> None:
    """Whoever is woken by a timer dozes off again after two minutes. This counts as if somebody had touched the mouse."""
    kernel32.SetThreadExecutionState(SYSTEM | DISPLAY)
