"""A voice that sounds like a person: Phonon, by Gradium, on this PC's own processor.

The model turns text into sound a twelfth of a second at a time and much faster than anybody talks, so the first word comes
at once and there is never a gap. It is one download. Who it sounds like is in the small files in `people`: each is what the
model needs to know about one of Gradium's own voices, kept from their official release in half the precision.
"""
from __future__ import annotations

import ctypes
import importlib.util
import logging
import os
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import HOME
from .tempo import Tempo

if TYPE_CHECKING:
    import numpy as np

    from .echo import Echo

log = logging.getLogger(__name__)

REPOSITORY, REVISION, MEGABYTES = "gradium/phonon-31m-en", "92741c5b07d085ff840e26fea8ce43110b87852f", 65
FILES = ("config.json", "tokenizer.json", "model.q8.gguf")
RATE = 24000
ENOUGH = .24                # seconds of sound that have to be there before the first word, and again after running dry
AHEAD = 1.5                 # seconds of sound that wait in line at most, so there is little to throw away when it's told to stop
STUCK = 3.0                 # seconds after which a loudspeaker that doesn't move won't

# Everybody it can sound like: what they are like, and how much louder they have to be to all sound equally loud.
SOMEBODY = "Maeve"
PEOPLE = {
    "Maeve": ("British, cheerful", 1.18), "Bryony": ("British, relaxed", 1.08), "Imogen": ("British, warm", 1.01),
    "Pippa": ("British, upbeat", 1.11), "Freya": ("British, bubbly", 1.24), "Elodie-Rose": ("British, crisp", 1.15),
    "Lottie": ("British, sparky", 1.15), "Tilly": ("British", 1.16), "Edwin": ("British, firm", .94), "Hugh": ("British, soft", .91),
    "Alfie": ("British, bright", .98), "Harper": ("American, friendly", 1.20), "Hadley": ("American, calm", 1.39),
    "Miles": ("American, lively", 1.51), "Preston": ("American, focused", 1.09), "Captain Silas Blackwater": ("pirate", 1.19),
    "Sir Bramwell": ("nervous knight", 1.03), "Fairy Godmother": ("what it says", 1.42),
}


class Natural:
    """All of it belongs to the thread of the mouth, except `possible`, `installed` and `download`."""

    def __init__(self, folder: Path = HOME / "models" / "phonon-31m-en") -> None:
        self._folder = Path(folder)
        self._engine: Any = None
        self._known: set[str] = set()

    @cached_property
    def possible(self) -> bool:
        """Whether this PC can do it. The engine is built for AVX2, like nearly every processor since 2013, and an older one
        would take the whole program down with it. So look first."""
        try:
            from numpy._core._multiarray_umath import __cpu_features__ as can
            return all(can.get(what) for what in ("AVX2", "FMA3", "F16C")) and importlib.util.find_spec("ptts") is not None
        except Exception:
            return False

    def installed(self) -> bool:
        return all((self._folder / name).is_file() for name in FILES)

    def download(self, on_progress: Callable[[float], None], cancel: threading.Event) -> None:
        """Fetch the model. Blocks until it's there or cancelled. Raises EarsError with a sentence for the user."""
        from .ears import EarsError, fetch
        fetch(REPOSITORY, MEGABYTES, self._folder, "|".join(map(re.escape, FILES)), "voice", on_progress, cancel, REVISION)
        if not cancel.is_set() and not self.installed():
            raise EarsError("Something is missing from the voice. Try again later.")

    def load(self, person: str) -> None:
        import numpy as np
        if self._engine is None:
            import ptts
            started = time.monotonic()
            ptts.set_num_threads(min(max((os.cpu_count() or 4) // 4, 2), 4))
            self._engine, self._known = ptts.TTS(str(self._folder), lang="en", quant="q8", rewrites="all"), set()
            log.info("voice ready in %.1f s", time.monotonic() - started)
        if person not in self._known:
            looks = np.load(Path(__file__).parent / "people" / f"{person}.npy")
            self._engine.add_voice_from_embedding(person, looks.astype("float32"))
            self._known.add(person)

    def unload(self) -> None:
        """Give the memory back."""
        self._engine = None

    def say(self, text: str, person: str, unwanted: Callable[[], bool], on_level: Callable[[float], None], speed: float = 1.0,
            held: Callable[[], bool] = lambda: False, echo: "Echo | None" = None) -> bool:
        """Say it, and come back when the last word was heard or nobody wants to hear it any more: False if so. While held() it
        waits in the middle of a word. echo gets to know everything that is played. Anything that goes wrong before the first
        word is raised, because then somebody else can still say it."""
        import numpy as np
        letters = [c for c in text if c.isalpha()]
        if sum(c > "\u024f" for c in letters) * 2 > len(letters):
            raise ValueError("that isn't written in our letters")
        self.load(person)
        gain, loudness, begun = PEOPLE[person][1], _Loudness(), time.monotonic()
        tempo, silence = Tempo(RATE, speed), lambda seconds: np.zeros(round(RATE * seconds), "float32")
        with self._engine.stream(aloud(text), voice=person) as sound:       # it starts to work on its own threads
            speaker = Loudspeaker(RATE)
            try:
                waiting = [silence(1 / 16)]                                 # some headphones swallow the first moment
                more, last, moved, waits = True, 0, begun, False
                echo and echo.begin(RATE)
                while more or speaker.busy:
                    if unwanted():
                        return False
                    if held() != waits:
                        waits = not waits
                        speaker.pause(waits)
                        echo and echo.pause(waits)
                        on_level(0.0)
                    if more and speaker.ahead < AHEAD:
                        piece = next(sound, None)
                        more = piece is not None
                        waiting += [np.clip(tempo.feed(piece * gain), -.98, .98)] if more else [np.clip(tempo.finish(), -.98, .98), silence(1 / 8)]
                        if speaker.busy or not more or sum(map(len, waiting)) > ENOUGH * RATE:
                            if not speaker.given:
                                log.info("first word after %.2f s", time.monotonic() - begun)
                            for piece in filter(len, waiting):
                                speaker.play(piece)
                                loudness.add(piece)
                                echo and echo.play(piece)
                            waiting.clear()
                    else:
                        time.sleep(.02)
                    heard, clock = speaker.heard, time.monotonic()
                    if waits or heard != last or not speaker.busy:
                        last, moved = heard, clock
                    elif clock - moved > STUCK:
                        raise OSError("the loudspeaker is stuck")
                    if not waits:
                        echo and echo.at(heard / RATE)
                        on_level(loudness.at(heard))
            except OSError as problem:
                if not speaker.given:
                    raise
                log.warning("stopped in the middle: %s", problem)
            finally:
                speaker.close()
                echo and echo.end()
                on_level(0.0)
        return True


class _Loudness:
    """How loud it is at any moment, from 0 to 1."""
    STEP = RATE // 40

    def __init__(self) -> None:
        self._steps: list[float] = []
        self._rest: Any = ()

    def add(self, piece: "np.ndarray") -> None:
        import numpy as np
        sound = np.concatenate([self._rest, piece])
        whole = len(sound) // self.STEP * self.STEP
        self._rest = sound[whole:]
        decibels = 10 * np.log10(np.maximum((sound[:whole].reshape(-1, self.STEP) ** 2).mean(1), 1e-9))
        self._steps += np.clip((decibels + 42) / 28, 0, 1).tolist()

    def at(self, sample: int) -> float:
        step = sample // self.STEP
        return self._steps[step] if step < len(self._steps) else 0.0


def aloud(text: str) -> str:
    """Written things the way a person would say them. The model does numbers, money, dates and degrees by itself."""
    text = re.sub(r"\b[A-Za-z]:\\(?:[^\\/:*?\"<>|\n]+\\)*([^\\/:*?\"<>|\s.,;!?)]+(?:\.\w+)?)", r"\1", text)       # only the end of a path
    text = re.sub(r"\.exe\b", "", text, flags=re.I)
    text = re.sub(r"\bCtrl\b", "Control", text, flags=re.I)
    text = re.sub(r"(?<=[A-Za-z])\+(?=[A-Za-z]\w*\b)", " ", text)
    text = re.sub(r"\b(RTX|GTX|RX) ?(\d\d)(\d\d)\b", lambda m: f"{m[1]} {m[2]} {'hundred' if m[3] == '00' else m[3]}", text)
    text = re.sub(r"\b(\d+)\.(\d{3,})\b", lambda m: f"{m[1]} point {' '.join(m[2])}", text)
    return text.replace("→", ", ").replace("•", ", ").replace("_", " ")


# --- the loudspeaker ---

class _Format(ctypes.Structure):        # WAVEFORMATEX
    _pack_ = 1
    _fields_ = [("tag", ctypes.c_uint16), ("channels", ctypes.c_uint16), ("rate", ctypes.c_uint32), ("bytes", ctypes.c_uint32),
                ("block", ctypes.c_uint16), ("bits", ctypes.c_uint16), ("more", ctypes.c_uint16)]


class _Piece(ctypes.Structure):         # WAVEHDR
    _fields_ = [("data", ctypes.c_void_p), ("size", ctypes.c_uint32), ("recorded", ctypes.c_uint32), ("user", ctypes.c_void_p),
                ("flags", ctypes.c_uint32), ("loops", ctypes.c_uint32), ("next", ctypes.c_void_p), ("reserved", ctypes.c_void_p)]


class _Time(ctypes.Structure):          # MMTIME
    _fields_ = [("kind", ctypes.c_uint32), ("value", ctypes.c_uint32), ("rest", ctypes.c_uint32)]


class Loudspeaker:
    """The loudspeaker that Windows uses, by its oldest and simplest door, winmm. Windows converts the sound to whatever the
    device likes, and takes it along when another device becomes the default one."""

    def __init__(self, rate: int) -> None:
        if sys.platform != "win32":
            raise OSError("no loudspeaker without Windows")
        self._mm = ctypes.WinDLL("winmm")
        for name in ("waveOutPrepareHeader", "waveOutWrite", "waveOutUnprepareHeader"):
            getattr(self._mm, name).argtypes = [ctypes.c_void_p, ctypes.POINTER(_Piece), ctypes.c_uint]
        self._mm.waveOutGetPosition.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Time), ctypes.c_uint]
        for name in ("waveOutReset", "waveOutClose", "waveOutPause", "waveOutRestart"):
            getattr(self._mm, name).argtypes = [ctypes.c_void_p]
        self._mm.waveOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint, ctypes.POINTER(_Format),
                                         ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        self._rate, self.given = rate, 0
        self._line: deque[tuple[_Piece, bytes]] = deque()
        self._handle = ctypes.c_void_p()
        problem = self._mm.waveOutOpen(ctypes.byref(self._handle), 0xFFFFFFFF, ctypes.byref(_Format(1, 1, rate, rate * 2, 2, 16, 0)),
                                       None, None, 0)       # 0xFFFFFFFF = whichever is the default
        if problem:
            raise OSError(f"no loudspeaker (winmm error {problem})")

    def play(self, samples: "np.ndarray") -> None:
        """Put it at the end of the line. Returns at once."""
        data = (samples * 32767).astype("<i2").tobytes()
        piece = _Piece(ctypes.cast(ctypes.c_char_p(data), ctypes.c_void_p), len(data))
        for step in (self._mm.waveOutPrepareHeader, self._mm.waveOutWrite):
            if problem := step(self._handle, ctypes.byref(piece), ctypes.sizeof(piece)):
                raise OSError(f"the loudspeaker is gone (winmm error {problem})")
        self._line.append((piece, data))        # both have to stay where they are until they were heard
        self.given += len(samples)

    @property
    def busy(self) -> bool:
        while self._line and self._line[0][0].flags & 1:        # 1 = done with this one
            piece, _data = self._line.popleft()
            self._mm.waveOutUnprepareHeader(self._handle, ctypes.byref(piece), ctypes.sizeof(piece))
        return bool(self._line)

    @property
    def heard(self) -> int:
        """How many samples have come out so far."""
        now = _Time(kind=2)                     # 2 = in samples, please. It may answer in bytes, 4, or not at all
        if self._mm.waveOutGetPosition(self._handle, ctypes.byref(now), ctypes.sizeof(now)) or now.kind not in (2, 4):
            return self.given
        return now.value // (2 if now.kind == 4 else 1)

    @property
    def ahead(self) -> float:
        """Seconds of sound still to come."""
        return (self.given - self.heard) / self._rate

    def pause(self, on: bool) -> None:
        """Stop where it is, or go on from there."""
        (self._mm.waveOutPause if on else self._mm.waveOutRestart)(self._handle)

    def close(self) -> None:
        self._mm.waveOutReset(self._handle)     # silence, at once
        while self._line:
            piece, _data = self._line.popleft()
            self._mm.waveOutUnprepareHeader(self._handle, ctypes.byref(piece), ctypes.sizeof(piece))
        self._mm.waveOutClose(self._handle)
