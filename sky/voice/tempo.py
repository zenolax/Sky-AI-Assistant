"""Makes somebody talk faster or slower, and sound just the same.

Playing a recording faster also makes it higher. So this takes short pieces of it instead, one after the other, and lays them over
each other further apart or closer together than they were. Each piece is taken from where the sound looks most like what would have
come next, which is why nobody hears the seams (WSOLA, after Verhelst and Roucos, 1993).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np


class Tempo:
    """Takes sound a piece at a time, as it comes, and gives back what is finished."""

    def __init__(self, rate: int, speed: float) -> None:
        import numpy as np
        self._speed = speed
        self._half = round(0.013 * rate)                # pieces of 26 ms, laid over each other by half
        self._reach = round(0.008 * rate)               # and taken up to this much earlier or later than planned
        self._window = (0.5 - 0.5 * np.cos(np.pi * (np.arange(2 * self._half) + 0.5) / self._half)).astype("float32")
        self._sound = np.zeros(self._reach, "float32")  # what has come in and is still needed
        self._gone = -self._reach                       # where in all of it that begins
        self._next = 0.0                                # where the next piece should be taken
        self._last = 0                                  # and where the last one was
        self._tail = np.zeros(self._half, "float32")
        self._first = True

    def feed(self, piece: "np.ndarray") -> "np.ndarray":
        import numpy as np
        if self._speed == 1.0:
            return piece
        self._sound = np.concatenate([self._sound, piece])
        return self._work()

    def finish(self) -> "np.ndarray":
        """The rest of it."""
        import numpy as np
        if self._speed == 1.0:
            return np.zeros(0, "float32")
        end = self._gone + len(self._sound)
        self._sound = np.concatenate([self._sound, np.zeros(4 * self._half + 2 * self._reach, "float32")])
        return self._work(end)

    def _work(self, end: float = float("inf")) -> "np.ndarray":
        import numpy as np
        out, half, reach = [], self._half, self._reach
        while self._next < end:
            goal = round(self._next)
            if max(goal + reach, self._last + half) + 2 * half > self._gone + len(self._sound):
                break
            at = goal if self._first else self._like(self._last + half, goal)
            piece = self._cut(at, 2 * half)
            if self._first:                             # nothing to lay it over yet
                self._tail, self._first = piece[:half] * self._window[half:], False
            piece = piece * self._window
            out.append(self._tail + piece[:half])
            self._tail, self._last = piece[half:], at
            self._next += half * self._speed
        spare = min(round(self._next) - reach, self._last + half) - self._gone
        if spare > 0:
            self._sound, self._gone = self._sound[spare:], self._gone + spare
        return np.concatenate(out) if out else np.zeros(0, "float32")

    def _cut(self, at: int, length: int) -> "np.ndarray":
        return self._sound[at - self._gone:at - self._gone + length]

    def _like(self, follows: int, goal: int) -> int:
        """Where near the goal it sounds most like what follows the last piece."""
        import numpy as np
        want, length = self._cut(follows, self._half), self._half
        area = self._cut(goal - self._reach, length + 2 * self._reach)
        match = np.correlate(area, want, "valid")
        energy = np.concatenate([[0.0], np.cumsum(area.astype("float64") ** 2)])
        match = match / np.sqrt(np.maximum(energy[length:] - energy[:-length], 1e-6))
        return goal - self._reach + int(match.argmax())
