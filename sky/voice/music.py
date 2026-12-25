"""Hears what the PC plays, and where the beat is.

Windows hands out a copy of what goes to the speakers. Nothing of it is kept for longer than it takes to find the beat, and it
never leaves this file: out come a number that goes up by one with every beat, how loud it is, and how high some bars are.

The beat is where the sound suddenly gets louder, again and again, at the same distance. So this looks a hundred times a second how
much louder every pitch has got, and tries which distance and which start fit best to the last few seconds. What it finds only pulls
gently at a clock that runs by itself: that one is right between the beats, too, and knows when the next one comes.
"""
from __future__ import annotations

import ctypes
import logging
import math
import struct
import threading
import time
from ctypes import wintypes
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger("sky.music")

LOOKS = 100                 # looks at the sound a second
WINDOW = 2048               # samples it looks at every time
MEMORY = 9                  # seconds of looks it remembers
NEWEST = 6                  # and how many of them have to do for the tempo
SLOWEST, FASTEST = 56, 190  # beats a minute it believes in
OWN = 112.0                 # and what it dances to without any music
BARS = 9                    # pitches it shows, low to high
LATE = 0.029                # seconds between a drum and the look that sees most of it
SILENT = 1e-3               # quieter than this is nothing
_Format = struct.Struct("<HHIIHHH")     # Windows' WAVEFORMATEX: kind, channels, rate, bytes a second, bytes a frame, bits, how much more


class Pulse(NamedTuple):
    """Where in the music we are."""
    beat: float             # goes up by one with every beat; whole numbers are on it
    sure: float             # how clear the beat is and whether the number above goes by it already, 0 to 1
    drive: float            # how loud this part is next to the rest of the song, 0 to 1
    back: int               # which beats have the snare drum: those where beat + back is odd
    bars: tuple[float, ...]
    pace: float             # beats a second
    quiet: float = 0.0      # seconds since the last sound, infinite when there never was any


class Beat:
    """Give it the sound as it comes, and ask it at any time."""

    def __init__(self, rate: int) -> None:
        import numpy as np
        self.rate, self._hop = rate, rate // LOOKS
        self._sound = np.zeros(WINDOW, "float32")
        self._rest = np.zeros(0, "float32")
        self._shape = np.hanning(WINDOW + 1)[:-1].astype("float32")
        pitches = np.geomspace(40, min(12000, rate * .45), 29)
        edges = np.unique(np.maximum(np.round(pitches * WINDOW / rate), 1).astype(int))
        self._edges, self._count = edges, np.diff(edges)
        middle = np.sqrt(edges[:-1] * edges[1:]) * rate / WINDOW
        self._low, self._high = middle < 160, middle > 2500
        self._before = np.zeros((3, len(edges) - 1), "float32")
        n = MEMORY * LOOKS
        self._rise = np.zeros(n, "float32")     # how much louder everything has got, look by look
        self._kick, self._snare = np.zeros(n, "float32"), np.zeros(n, "float32")        # the same for low and for high sounds
        self._looks = 0
        self._bar_of = np.minimum((np.arange(len(edges) - 1) * BARS / (len(edges) - 1)).astype(int), BARS - 1)
        self._bars, self._top = np.zeros(BARS, "float32"), np.full(BARS, .2, "float32")
        self._now, self._long = 0.0, 0.0        # how loud it is, and how loud the song gets
        self._at = 0.0                          # when the newest look was
        self.heard = self._began = -math.inf    # when there was a sound the last time, and when it began
        self._found: tuple[float, float] | None = None          # looks from beat to beat, and when one of them was
        self._doubt = self._votes = 0
        self._clock = (0.0, 0.0, OWN / 60)      # at this time we were at this beat, and go on at this pace
        self._off, self._hurry = 0.0, 2.6       # how many beats the clock still has to catch up, and how quickly it does
        self._sure, self._back, self._sides = 0.0, 0, 0.0
        self._lock = threading.Lock()

    def start(self, since: float) -> None:
        """The clock has been running since then."""
        self._clock = (since, 0.0, OWN / 60)

    def take_over(self, old: "Beat") -> None:
        """Go on where another one was."""
        now = time.perf_counter()
        self._clock, self.heard, self._back = (now, old.pulse(now).beat, old.pulse(now).pace), old.heard, old.pulse(now).back

    # --- listening ---

    def feed(self, sound: "np.ndarray", at: float) -> None:
        """One channel, -1 to 1, and when the last of it was played."""
        import numpy as np
        sound = np.concatenate([self._rest, sound])
        count, rate = len(sound) // self._hop, self._hop * LOOKS
        for n in range(count):
            piece = sound[n * self._hop:(n + 1) * self._hop]
            self._sound = np.concatenate([self._sound[self._hop:], piece])
            self._look(at - (len(sound) - (n + 1) * self._hop) / rate)
        self._rest = sound[count * self._hop:]

    def quiet(self, at: float) -> None:
        """Nothing is being played at all, and then Windows hands out nothing."""
        import numpy as np
        if at - self._at > .1:
            self.feed(np.zeros(min(int((at - self._at) * LOOKS), LOOKS) * self._hop, "float32"), at)

    def _look(self, at: float) -> None:
        import numpy as np
        power = np.abs(np.fft.rfft(self._sound * self._shape)) ** 2
        power = np.add.reduceat(power[:self._edges[-1]], self._edges[:-1]) / self._count
        loud = np.log1p(np.sqrt(power) * 1.5)
        before = np.maximum(self._before[0], np.maximum(np.roll(self._before[0], 1), np.roll(self._before[0], -1)))
        up = np.maximum(loud - before, 0)       # than it and its neighbours were three looks ago, or a singer's vibrato would count
        self._before = np.concatenate([self._before[1:], loud[None].astype("float32")])
        for memory, value in ((self._rise, up.mean()), (self._kick, up[self._low].mean()), (self._snare, up[self._high].mean())):
            memory[:-1] = memory[1:]
            memory[-1] = value
        self._at, self._looks = at, self._looks + 1

        now = float(np.sqrt(np.mean(self._sound[-self._hop * 4:] ** 2)))
        if now > SILENT:
            if at - self.heard > 1.0:
                self._began = at                # a new song, as far as we know
            self.heard = at
        self._now += (now - self._now) * .04
        self._long = max(self._long * .9994, self._now)
        bars = np.array([loud[self._bar_of == n].max() for n in range(BARS)], "float32")
        self._top = np.maximum(self._top * .9992, np.maximum(bars, .2))
        bars = np.clip(bars / self._top, 0, 1) ** 2.2 * (now > SILENT)
        self._bars += (bars - self._bars) * np.where(bars > self._bars, .55, .11)

        if self._looks % 25 == 0:
            self._search(at)

    # --- finding the beat ---

    def _search(self, at: float) -> None:
        """Which distance and which start fit the last few seconds best."""
        import numpy as np
        if at - self.heard > 1.0 or at - self._began < 2.4:
            self._sure *= .8
            self._found, self._doubt = None if self._sure < .1 else self._found, 0
            return
        have = min(int((at - self._began + .3) * LOOKS), self._looks, len(self._rise))
        rise = self._rise[-have:] - _smooth(self._rise[-have:], 60)     # only what sticks out of its surroundings
        rise = np.maximum(rise, 0)
        rise = _smooth(rise / (np.sqrt(np.mean(rise ** 2)) + 1e-6), 2)
        coarse = self._distance(rise[-NEWEST * LOOKS:])                 # a new song doesn't wait until the old one is forgotten
        near = self._found[0] if self._found else coarse
        coarse *= 2.0 ** round(math.log2(near / coarse))                # twice or half as quick is for _level to say
        best = self._fit(rise, near, .05 if self._found else .08)
        if self._found and abs(math.log2(coarse / near)) > .07:         # something else fits the whole better. Once is no reason to change
            other = self._fit(rise, coarse, .08)
            self._doubt += 1 if other[2] > best[2] * 1.12 else 0
            if self._doubt >= 3:
                best, self._doubt = other, 0
        else:
            self._doubt = 0
        other = self._level(*best)
        self._votes = self._votes + 1 if other != best else 0
        if self._votes > (4 if self._sure > .3 else 0):                 # it isn't talked out of a tempo by one drum fill
            best, self._votes = other, 0
        distance, since, clear = best
        self._found = distance, at - LATE - since / LOOKS
        self._sure += (min(max((clear - .9) / 1.6, 0), 1) - self._sure) * .35
        self._set_clock(at)
        self._sides_of(distance, since)

    def _level(self, distance: float, since: float, clear: float) -> tuple[float, float, float]:
        """A quick song fits just as well when only every other beat is counted, and a slow one when twice as many are. What is hit
        tells them apart: in a quick song the places in between are hit as hard, and the snare drum comes on every other beat."""
        import numpy as np

        def hits(memory: "np.ndarray", between: float = 0.0, count: int = 12) -> "np.ndarray":
            places = len(memory) - 1 - np.round(since + distance * (np.arange(count) + between)).astype(int)
            places = places[places > 2]
            return memory[np.clip(places[:, None] + np.arange(-2, 3), 0, len(memory) - 1)].max(1) if len(places) else np.zeros(1)
        if 60 * LOOKS / distance * 2 <= FASTEST:
            harder, snare = (hits(memory, .5).mean() / (hits(memory).mean() + 1e-6) for memory in (self._rise, self._snare))
            if harder > .84 or harder > .6 and snare > 2.5:
                return distance / 2, since % (distance / 2), clear
        elif 60 * LOOKS / distance > 116 and distance * 2 < 60 * LOOKS / SLOWEST:
            loud, snare = hits(self._rise), hits(self._snare, count=16)
            sides = loud[::2].mean(), loud[1::2].mean()
            rare = lambda k: float(np.corrcoef(snare[k:], snare[:-k])[0, 1]) if len(snare) >= 10 and min(snare[k:].std(), snare[:-k].std()) > 1e-6 else 0.0
            if min(sides) < .10 * max(sides) or rare(2) < .2 and rare(4) > .5:
                even, odd = ((loud + hits(self._kick) + hits(self._snare))[n::2].mean() for n in (0, 1))
                return distance * 2, since + (distance if odd > even else 0), clear
        return distance, since, clear

    def _distance(self, rise: "np.ndarray") -> float:
        """From one beat to the next, in looks: where the sound is most like itself some time ago."""
        import numpy as np
        n = 1 << (2 * len(rise) - 1).bit_length()
        same = np.fft.irfft(np.abs(np.fft.rfft(rise - rise.mean(), n)) ** 2)[:len(rise)]
        same = same / (np.arange(len(rise), 0, -1) + 200)               # what is long ago has fewer looks to compare
        tries = np.geomspace(60 * LOOKS / FASTEST, 60 * LOOKS / SLOWEST, 150)
        score = np.zeros(len(tries))
        for times, weight in ((1, 1.0), (2, .8), (3, .35), (4, .55)):
            score += weight * np.interp(tries * times, np.arange(len(same)), same, right=0)
        score *= np.exp(-.5 * (np.log2(tries / (60 * LOOKS / 118)) / .75) ** 2)         # people like to dance at about 118
        return float(tries[int(np.argmax(score))])

    def _fit(self, rise: "np.ndarray", near: float, width: float) -> tuple[float, float, float]:
        """The distance close to this one, and how many looks ago the last beat was, so that most of what rises is on a beat.
        And how much more is there than anywhere else."""
        import numpy as np
        count = min(int(len(rise) / near / (1 + width)) - 1, 14)
        if count < 3:
            return near, 0.0, 0.0
        distances = np.clip(near * np.linspace(1 - width, 1 + width, 41), 60 * LOOKS / FASTEST, 60 * LOOKS / SLOWEST)
        starts = np.arange(0, int(near * (1 + width)) + 1, dtype=np.float64)
        places = len(rise) - 1 - (starts[None, :, None] + distances[:, None, None] * np.arange(count))
        left = np.clip(places.astype(int), 0, len(rise) - 2)
        part = places - left
        weight = .90 ** np.arange(count)                                # what was long ago counts less
        sums = ((rise[left] * (1 - part) + rise[left + 1] * part) * weight).sum(-1) / weight.sum()
        sums = np.where(starts[None] < distances[:, None], sums, 0)
        d, s = np.unravel_index(int(np.argmax(sums)), sums.shape)
        row = sums[d][:int(distances[d])]
        a, b, c = (row[(s + k) % len(row)] for k in (-1, 0, 1))
        s = s + (.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c < -1e-9 else 0)
        return float(distances[d]), float(s), float((row.max() - row.mean()) / (row.std() + .15))

    def _set_clock(self, at: float) -> None:
        """Let the clock run at the pace of the music, and find out how far off it is."""
        distance, there = self._found
        pace = LOOKS / distance
        with self._lock:
            beat = self._read(at)
            if self._sure < .12:
                pace = self._clock[2]
            want = (at - there) * pace                                  # beats since the last one we know of
            off = (want - beat + .5) % 1 - .5
            self._clock, self._off = (at, beat, pace), off if self._sure >= .12 else 0.0
            self._hurry = 6.0 if self._sure < .5 else 2.6               # nobody dances properly before it is sure

    def _read(self, now: float) -> float:
        when, beat, pace = self._clock
        gone = max(now - when, 0)
        caught_up = self._off * (1 - math.exp(-gone * self._hurry))
        return beat + max(gone * pace + caught_up, gone * pace * .35)   # slower or quicker for a moment, but never back

    def _sides_of(self, distance: float, since: float) -> None:
        """Every other beat has the snare drum. Which ones?"""
        import numpy as np
        places = len(self._rise) - 1 - np.round(since + distance * np.arange(8)).astype(int)
        around = np.arange(-2, 3)
        places = np.clip(places[:, None] + around, 0, len(self._rise) - 1)
        kick, snare = (each[places].max(1) for each in (self._kick, self._snare))
        side = kick / (kick.mean() + 1e-6) - snare / (snare.mean() + 1e-6)              # above 0 is more of a kick
        with self._lock:
            last = round(self._read(self._at) - since / distance)
        kicks_on_even = float(np.mean(side * np.where((last - np.arange(8)) % 2 == 0, 1, -1)))
        self._sides = self._sides * .85 + kicks_on_even * .15
        if abs(self._sides) > .05:
            self._back = 0 if self._sides > 0 else 1

    # --- asking ---

    def pulse(self, now: float) -> Pulse:
        with self._lock:
            beat, pace = self._read(now), self._clock[2]
            sure = self._sure * max(1 - 3 * abs(self._off) * math.exp(-max(now - self._clock[0], 0) * self._hurry), 0)
        drive = min(max(1 + math.log10(max(self._now, 1e-5) / max(self._long, 1e-5)) * 1.6, 0), 1) if self._long > SILENT else 0.0
        return Pulse(beat, sure, drive, self._back, tuple(float(x) for x in self._bars), pace, max(now - self.heard, 0))


def _smooth(x: "np.ndarray", around: int) -> "np.ndarray":
    """Every value becomes the mean of those around it."""
    import numpy as np
    total = np.concatenate([[0], np.cumsum(x, dtype=np.float64)])
    n = np.arange(len(x))
    left, right = np.maximum(n - around, 0), np.minimum(n + around + 1, len(x))
    return ((total[right] - total[left]) / (right - left)).astype("float32")


class Music:
    """Listens to the speakers until it is closed, on a thread of its own."""

    def __init__(self) -> None:
        self._beat: Beat | None = None
        self._over = threading.Event()
        self._since = time.perf_counter()
        self._thread = threading.Thread(target=self._run, name="music", daemon=True)
        self._thread.start()

    def pulse(self, now: float) -> Pulse:
        """Where in the music we are. Without any, in the one it makes up itself."""
        beat = self._beat
        if beat:
            return beat.pulse(now)
        return Pulse((now - self._since) * OWN / 60, 0.0, 0.0, 0, (0.0,) * BARS, OWN / 60, math.inf)

    @property
    def quiet(self) -> float:
        """For how many seconds nothing has been played. Infinite when nothing ever was."""
        return time.perf_counter() - self._beat.heard if self._beat else math.inf

    def close(self) -> None:
        self._over.set()

    def _run(self) -> None:
        said, wait = "", .5
        while not self._over.is_set():
            began = time.perf_counter()
            try:
                self._listen()
            except Exception as problem:            # there may be no speakers at all, and it can dance without them
                if str(problem) != said:
                    said = str(problem)
                    log.info("can't hear what the PC plays: %s", said, exc_info=not isinstance(problem, (OSError, _problem())))
            wait = .3 if time.perf_counter() - began > 5 else min(wait * 2, 10)
            self._over.wait(wait)

    def _listen(self) -> None:
        """Until the user chooses other speakers, or they are pulled out."""
        with _Speakers() as speakers:
            log.info("listening to what the PC plays: %d a second, %d channels", speakers.rate, speakers.channels)
            old = self._beat
            if old is None or old.rate != speakers.rate:
                beat = Beat(speakers.rate)
                if old:
                    beat.take_over(old)
                else:
                    beat.start(self._since)
                self._beat = beat
            looked = last = time.perf_counter()
            while not self._over.wait(.01):
                now = time.perf_counter()
                for sound, at in speakers.take():
                    self._beat.feed(sound, at if now - .5 < at < now + .1 else now)
                    last = now
                if now - last > .1:
                    self._beat.quiet(now)
                if now - looked > 2:
                    looked = now
                    if speakers.others():
                        return


def _problem() -> type[Exception]:
    from ..contracts import DesktopError
    return DesktopError


class _Speakers:
    """What goes to the speakers, a hundredth of a second at a time. Windows calls it loopback."""

    LOOPBACK = 0x00020000

    @staticmethod
    def _device():
        from ..hands import direct
        return direct.speakers()

    def __enter__(self) -> "_Speakers":
        import numpy as np

        from ..hands import direct
        self._np = np
        device = self._device()
        self._name = self._id(device)
        self._client = client = direct.part_of(device, "{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}")
        form = client.get(8)                                    # numbers of: get mix format, initialize, get service, start, stop
        try:
            kind, self.channels, self.rate, _bytes, self._frame, bits, _more = _Format.unpack(ctypes.string_at(form, _Format.size))
            sub = ctypes.string_at(form + 24, 4) if kind == 0xFFFE else b""             # then the real kind comes further back
            kind = int.from_bytes(sub, "little") if sub else kind
            if (kind, bits) not in ((3, 32), (1, 16), (1, 32)):
                raise OSError(f"the sound comes in a way I don't know: {kind}, {bits} bits")
            self._type = {(3, 32): "<f4", (1, 16): "<i2", (1, 32): "<i4"}[kind, bits]
            shared, buffer = 0, 2_000_000                       # that is 0.2 seconds
            client.call(3, shared, self.LOOPBACK, buffer, 0, form, None,
                        types=(ctypes.c_int, wintypes.DWORD, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_void_p, ctypes.c_void_p))
        finally:
            ctypes.WinDLL("ole32").CoTaskMemFree(ctypes.c_void_p(form))
        self._capture = direct.Com(client.get(14, direct.guid("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}"), types=(ctypes.c_void_p,)))
        ticks, second = ctypes.c_longlong(), ctypes.c_longlong()
        ctypes.WinDLL("kernel32").QueryPerformanceFrequency(ctypes.byref(second))
        ctypes.WinDLL("kernel32").QueryPerformanceCounter(ctypes.byref(ticks))
        self._shift = time.perf_counter() - ticks.value / second.value                  # Windows' clock and Python's
        client.call(10)
        return self

    def __exit__(self, *_error) -> None:
        try:
            self._client.call(11)
        except Exception:
            pass                                                # it was pulled out

    def take(self) -> "list[tuple[np.ndarray, float]]":
        """What has been played since the last time: one channel, and when the last of it was."""
        np, found = self._np, []
        while self._capture.get(5, kind=wintypes.UINT):         # numbers of: next packet size, get buffer, release buffer
            data, count, flags, _place, when = ctypes.c_void_p(), wintypes.UINT(), wintypes.DWORD(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
            self._capture.call(3, *(ctypes.byref(each) for each in (data, count, flags, _place, when)), types=(ctypes.c_void_p,) * 5, fine=range(2**31))
            if not count.value:
                break
            if flags.value & 2 or not data.value:               # silence, and there may be anything in the buffer
                sound = np.zeros(count.value, "float32")
            else:
                raw = np.frombuffer(ctypes.string_at(data.value, count.value * self._frame), self._type)
                sound = raw.reshape(count.value, -1)[:, :self.channels].mean(1, dtype="float32")
                sound = sound if self._type == "<f4" else sound / (32768 if self._type == "<i2" else 2147483648)
            self._capture.call(4, count.value, types=(wintypes.UINT,), fine=range(2**31))
            found.append((sound.astype("float32"), when.value / 1e7 + self._shift + count.value / self.rate))
        return found

    def others(self) -> bool:
        """Whether the user has switched to other speakers."""
        return self._id(self._device()) != self._name

    @staticmethod
    def _id(device) -> str:
        found = device.get(5)
        try:
            return ctypes.wstring_at(found)
        finally:
            ctypes.WinDLL("ole32").CoTaskMemFree(ctypes.c_void_p(found))
