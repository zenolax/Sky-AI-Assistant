"""Takes our own voice out of what the microphone hears, so that somebody can be heard while we talk.

What comes out of the loudspeaker is known to the sample. What the microphone makes of it depends on the room, and this
finds out how while it goes: a filter that turns the one into the other, corrected a little with every sixteenth of a
second (a Kalman filter for partitioned blocks, after Enzner and Vary, 2006). What it predicts is taken away, and what is
left of us after that gets turned down. With headphones there is nothing to take away, and nothing is.
"""
from __future__ import annotations

import math
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np

RATE = 16000
BLOCK = 256                 # samples it works on at once: 16 ms
PARTS = 28                  # blocks a sound may take from the loudspeaker to the microphone and around the room: 0.45 s
FORGETS = 0.9998            # how much of what it knows it still believes a block later
ALIKE = -6.5                # how much something we say has to sound like our name to be taken for it, as in wake.py
ENOUGH = 16                 # blocks with us in them it takes to find out how much the clock is off
SURE = 2.5                  # seconds of us after which it's clear whether the microphone hears us


class Echo:
    """The mouth says what it plays and how far it is, on its thread. Whoever listens hands over what the microphone hears."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ours: list[Any] = []              # what we play, 16000 samples a second
        self._ahead: float | None = None        # how much further the loudspeaker is than the clock, in seconds
        self._cut: int | None = None            # nothing after this was played, because somebody stopped us
        self._resampler: Any = None
        self._until = 0.0                       # the room is quiet again by then
        self._turn = 0
        self._room: _Room | None = None
        self._best: _Filter | None = None       # what the last thing we said taught us about the room
        self.spotter: Any = None                # hears whether we say our own name, or something like it
        self._heard: bool | None = None         # whether the microphone heard us the last time

    # --- the mouth ---

    def begin(self, rate: int) -> None:
        """We are about to say something."""
        from .ears import _Resampler
        with self._lock:
            self._ours, self._ahead, self._cut, self._until = [], None, None, math.inf
            self._resampler = _Resampler(rate) if rate != RATE else None
            self._turn += 1

    def play(self, piece: "np.ndarray") -> None:
        """This comes next."""
        with self._lock:
            self._ours.append(self._resampler.feed(piece) if self._resampler else piece)

    def at(self, seconds: float) -> None:
        """The loudspeaker has got this far. It says so in steps and a little late, never early."""
        if seconds > 0:
            ahead = seconds - time.monotonic()
            with self._lock:
                if self._cut is None:
                    self._ahead = ahead if self._ahead is None or abs(ahead - self._ahead) > 0.25 else max(ahead, self._ahead)

    def pause(self, on: bool) -> None:
        """We stopped in the middle, or go on."""
        with self._lock:
            if on:
                self._stop()
            else:
                self._ahead = self._cut = None

    def end(self) -> None:
        """That's it, or somebody stopped us. The room needs a moment longer."""
        with self._lock:
            self._stop()
            self._until = time.monotonic() + PARTS * BLOCK / RATE

    def _stop(self) -> None:
        if self._cut is None:
            self._cut = round((time.monotonic() + self._ahead) * RATE) if self._ahead is not None else 0

    @property
    def around(self) -> bool:
        """Whether something of us may still be in the room."""
        return time.monotonic() < self._until

    # --- the ears ---

    def clean(self, frame: "np.ndarray", clock: float) -> "np.ndarray":
        """The frame without our voice. clock is when its last sample was recorded, more or less, but always as much off."""
        import numpy as np
        with self._lock:
            turn, ahead = self._turn, self._ahead
            if len(self._ours) > 1:
                self._ours = [np.concatenate(self._ours)]
            ours = self._ours[0][:self._cut] if self._ours and ahead is not None else None
        if self._room is None or self._room.turn != turn:
            if ours is None:
                return frame                        # not a sound yet
            self._keep()
            self._room = _Room(turn, self._best, self.spotter)
        return self._room.clean(frame, round((clock + (ahead or 0)) * RATE), ours)

    def rest(self) -> None:
        """The room is quiet again."""
        if self._room:
            self._keep()
            self._room = None

    @property
    def heard(self) -> bool | None:
        """Whether the microphone hears us at all, which it doesn't with headphones. None while that isn't clear."""
        now = self._room.heard if self._room else None
        return self._heard if now is None else now

    @property
    def ours(self) -> bool:
        """Whether what the microphone heard in the last moment was mostly us."""
        return self._room is not None and self._room.ours

    @property
    def says_it(self) -> bool:
        """Whether we have just said something ourselves that sounds like our name: "C drive", "the sky", "ask I"."""
        return self._room is not None and self._room.says_it

    def _keep(self) -> None:
        if self._room and self._room.heard is not None:
            self._heard = self._room.heard
        if self._room and self._room.after < 0.5 * self._room.before:
            self._best = self._room.best


class _Room:
    """One thing we say, from the first word to the last."""

    def __init__(self, turn: int, known: "_Filter | None", spotter: Any = None) -> None:
        import numpy as np
        self.turn = turn
        self._filters = [_Filter(), *([known.copy()] if known else [])]     # the room may have changed, so always start afresh, too
        self._left = [1.0] * len(self._filters)     # how much each of them leaves over
        self.best = self._filters[-1]
        self._place: int | None = None              # how far we are in our own sound
        self._quiet = _Quieter()
        self._blocks = 0                            # with us in them
        self.before = self.after = 1e-9             # how loud it is on average, with and without us
        self._now = [1e-9, 1e-9]                    # the same for the last moment
        self._aligned = known is None
        self._first: list[tuple[Any, Any]] = []
        self._sounding = 0                          # blocks of these with a sound of ours in them
        self._zeros = np.zeros(BLOCK, "float32")
        self._spotter, self._frames, self._said_it = spotter, 0, -math.inf
        if spotter:
            spotter.reset()

    @property
    def says_it(self) -> bool:
        return (self._frames - self._said_it) * 2 * BLOCK < 0.8 * RATE

    @property
    def heard(self) -> bool | None:
        if self.after < 0.6 * self.before and self._blocks * BLOCK > 0.5 * RATE:
            return True
        return None if self._blocks * BLOCK < SURE * RATE else False

    @property
    def ours(self) -> bool:
        return self._now[1] < 0.12 * self._now[0]

    def clean(self, frame: "np.ndarray", place: int, ours: "np.ndarray | None") -> "np.ndarray":
        """place is how far we are by the end of the frame. ours is None while nothing is played."""
        import numpy as np
        place -= len(frame)
        if ours is None:
            ours = self._zeros[:0]
        elif self._place is None or abs(place - self._place) > 0.04 * RATE:
            self._place = place                     # there was a gap, or the sound got stuck
        self._place, out = self._place or 0, []
        self._frames += 1
        if self._spotter and len(ours):
            coming = ours[max(self._place, 0):max(self._place + len(frame), 0)]
            if len(coming) == len(frame) and self._spotter.feed(coming) > ALIKE:
                self._said_it = self._frames
        for at in range(0, len(frame), BLOCK):
            block, start = frame[at:at + BLOCK], self._place
            said = ours[max(start, 0):max(start + BLOCK, 0)]
            if len(said) < BLOCK:                   # before the first word, or after the last
                said = np.concatenate([self._zeros[:min(max(-start, 0), BLOCK)], said])
                said = np.concatenate([said, self._zeros[:BLOCK - len(said)]])
            out.append(self._block(block, said))
            self._place += BLOCK
        return np.concatenate(out)

    def _block(self, block: "np.ndarray", said: "np.ndarray") -> "np.ndarray":
        if not self._aligned:
            self._align(block, said)
        left = [each.feed(block, said) for each in self._filters]
        powers = [float((rest ** 2).mean()) for rest in left]
        self._left = [0.9 * before + 0.1 * now for before, now in zip(self._left, powers)]
        best = min(range(len(left)), key=lambda n: self._left[n])
        self.best = self._filters[best]
        both = float((block ** 2).mean()), powers[best]
        if float((said ** 2).mean()) > 1e-6:
            self._blocks += 1
            self.before, self.after = (0.98 * old + 0.02 * new for old, new in zip((self.before, self.after), both))
        self._now = [0.94 * old + 0.06 * new for old, new in zip(self._now, both)]
        return self._quiet.feed(left[best], self.best.echo)

    def _align(self, block: "np.ndarray", said: "np.ndarray") -> None:
        """The clock is off by a few hundredths of a second, differently every time. So see by how much, and move what we know."""
        import numpy as np
        self._first.append((block, said))
        self._sounding += float((said ** 2).mean()) > 1e-5
        if self._sounding < ENOUGH:
            del self._first[:-3 * ENOUGH]           # the silence before the first word says nothing
            return
        self._aligned = True
        mic, ours = (np.concatenate([pair[n] for pair in self._first]) for n in (0, 1))
        known, size = self._filters[1], 2 * len(mic)
        guess = np.convolve(ours, known.response())[:len(mic)]
        if float((guess ** 2).mean()) < 1e-9:
            return
        a, b = np.fft.rfft(mic, size), np.fft.rfft(guess, size)
        cross = a * b.conj()
        match = np.fft.irfft(cross / (np.abs(cross) ** 0.7 + 1e-9), size)
        reach = round(0.05 * RATE)
        around = np.concatenate([match[-reach:], match[:reach + 1]])
        shift = int(around.argmax()) - reach
        known.shift(shift)
        for pair in self._first[:-1]:               # what was missed meanwhile
            known.feed(*pair)
        self._first.clear()


class _Filter:
    """What the room does to a sound, in PARTS pieces of BLOCK samples each, for every pitch."""

    def __init__(self) -> None:
        import numpy as np
        pitches = BLOCK + 1
        self._weights = np.zeros((PARTS, pitches), "complex64")
        self._doubt = np.full((PARTS, pitches), 1.0, "float32")         # how wrong each of them may be
        self._said = np.zeros((PARTS, pitches), "complex64")            # what we said lately, the newest first
        self._noise = np.full(pitches, 1e-3, "float32")                 # what isn't us, for every pitch
        self._last = np.zeros(BLOCK, "float32")
        self.echo = np.zeros(BLOCK, "float32")                          # the last block as it would be with only us in it

    def copy(self) -> "_Filter":
        import numpy as np
        other = _Filter()
        other._weights, other._doubt = self._weights.copy(), np.maximum(self._doubt, 1e-3)
        return other

    def response(self) -> "np.ndarray":
        import numpy as np
        return np.fft.irfft(self._weights, 2 * BLOCK, axis=1)[:, :BLOCK].reshape(-1).astype("float32")

    def shift(self, samples: int) -> None:
        import numpy as np
        whole = np.roll(self.response(), samples)
        if samples > 0:
            whole[:samples] = 0
        elif samples < 0:
            whole[samples:] = 0
        parts = np.pad(whole.reshape(PARTS, BLOCK), ((0, 0), (0, BLOCK)))
        self._weights = np.fft.rfft(parts, axis=1).astype("complex64")

    def feed(self, block: "np.ndarray", said: "np.ndarray") -> "np.ndarray":
        """What is left of a block without us."""
        import numpy as np
        self._said = np.roll(self._said, 1, axis=0)
        self._said[0] = np.fft.rfft(np.concatenate([self._last, said]))
        self._last = said
        self.echo = np.fft.irfft((self._said * self._weights).sum(0))[BLOCK:].astype("float32")
        left = block - self.echo
        spectrum = np.fft.rfft(np.concatenate([np.zeros(BLOCK, "float32"), left])).astype("complex64")
        power = self._said.real ** 2 + self._said.imag ** 2
        self._noise = 0.8 * self._noise + 0.2 * (spectrum.real ** 2 + spectrum.imag ** 2)
        step = self._doubt / ((self._doubt * power).sum(0) + 2 * self._noise + 1e-7)
        change = np.fft.irfft(step * self._said.conj() * spectrum, axis=1)
        change[:, BLOCK:] = 0
        self._weights += np.fft.rfft(change, axis=1).astype("complex64")
        self._doubt = np.clip(self._doubt * (1 - 0.5 * step * power) * FORGETS ** 2
                              + (1 - FORGETS ** 2) * (self._weights.real ** 2 + self._weights.imag ** 2), 1e-9, 10).astype("float32")
        return left


class _Quieter:
    """Turns down what is left of us, pitch by pitch, going by how much of us there was."""

    def __init__(self) -> None:
        import numpy as np
        self._window = np.sqrt(np.hanning(2 * BLOCK + 1)[:-1]).astype("float32")
        self._before = np.zeros((2, BLOCK), "float32")
        self._tail = np.zeros(BLOCK, "float32")
        self._echo = self._all = np.full(BLOCK + 1, 1e-6, "float32")
        self._share = np.full(BLOCK + 1, 0.3, "float32")        # of our echo that is still there after the filter

    def feed(self, left: "np.ndarray", echo: "np.ndarray") -> "np.ndarray":
        import numpy as np
        now = np.stack([left, echo])
        both = np.fft.rfft(np.concatenate([self._before, now], axis=1) * self._window, axis=1)
        self._before = now
        power = both.real ** 2 + both.imag ** 2
        self._all, self._echo = 0.5 * self._all + 0.5 * power[0], np.maximum(0.6 * self._echo, power[1])
        share = np.clip(self._all / (self._echo + 1e-6), 0, 1)
        self._share = np.where(share < self._share, 0.9 * self._share + 0.1 * share, self._share + 0.004 * (share - self._share))
        gain = np.clip(1 - 2.0 * self._share * self._echo / (self._all + 1e-9), 0.08, 1)
        sound = np.fft.irfft(both[0] * gain) * self._window
        out, self._tail = self._tail + sound[:BLOCK], sound[BLOCK:]
        return out.astype("float32")
