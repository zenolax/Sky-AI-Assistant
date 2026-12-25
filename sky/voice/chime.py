"""The bell of timers, alarms and reminders: three soft notes, again and again until somebody has heard them."""
from __future__ import annotations

import logging
import sys
import wave
from pathlib import Path

from .. import config

log = logging.getLogger("sky.chime")
RATE, EVERY = 44100, 3.4        # seconds from one ringing to the next
NOTES = ((0.0, 659.26), (.16, 830.61), (.32, 1318.5))       # when, and how high


def make() -> bytes:
    """One round of it: 16 bits, one channel."""
    import numpy as np
    out = np.zeros(int(RATE * EVERY))
    for at, high in NOTES:
        t = np.arange(int(RATE * 1.6)) / RATE
        # Like a small bar of wood: the overtones are gone in no time, and the note stays a little.
        note = sum(loud * np.sin(2 * np.pi * high * times * t) * np.exp(-t * fade) for times, loud, fade in ((1, 1, 4.2), (3.93, .22, 16), (9.2, .06, 40)))
        note *= np.minimum(t / .004, 1)
        start = int(RATE * at)
        out[start:start + len(note)] += note[:len(out) - start]
    return (out / abs(out).max() * .42 * 32767).astype("<i2").tobytes()


def _file() -> Path:
    path = config.HOME / "chime.wav"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as file:
            file.setparams((1, 2, RATE, 0, "NONE", ""))
            file.writeframes(make())
    return path


def ring(on: bool = True) -> None:
    """Start or stop it. Never raises: a silent reminder is still a reminder."""
    if sys.platform != "win32":
        return
    import winsound
    try:
        if on:
            winsound.PlaySound(str(_file()), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP | winsound.SND_NODEFAULT)
        else:
            winsound.PlaySound(None, 0)
    except (OSError, RuntimeError) as error:
        log.info("no bell: %s", error)
