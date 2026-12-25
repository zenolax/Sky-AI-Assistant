"""Waits for its name, so that "Sky, open Spotify" works without touching anything.

Three steps, and each one only bothers the next when there is a reason to. A speech detector notices that somebody talks.
A small model that knows nothing but the sound of "sky" notices when that comes up. Together they need less than one percent
of one processor core in a quiet room, and a few while somebody talks. Only then does the speech model write down the last
second or two, and address.py looks whether it was a name ("Sky, open...", "Hey Sky") or the sky, Skype or this guy.

All of it happens on this PC. Nothing is written down anywhere; the microphone's memory is a few seconds long and gets
overwritten all the time.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import address, ears, tongues
from .ears import FRAME, RATE, EarsError

if TYPE_CHECKING:
    import numpy as np

    from .echo import Echo

log = logging.getLogger(__name__)

LIKE = -5.0             # how much it has to sound like "sky", as a logarithm; 0 is certain
GAP = round(0.55 * RATE / FRAME)        # frames of silence after which somebody has finished a sentence
BEFORE = round(0.35 * RATE / FRAME)     # frames kept from before the first word, which begins softly
EARLY = 2.4             # seconds. Whoever talks to us says the name by then, and not after half a story
LONG = round(ears.MEMORY * RATE / FRAME) - BEFORE
MORE = round(0.3 * RATE / FRAME)        # frames to wait for the rest of the name, once it is quiet enough to hear it
PATIENCE = 6.0          # seconds we wait in the middle of a sentence at most


class Wake:
    """Listens from the moment it is made until close()."""

    def __init__(self, ear: ears.Ears, busy: Callable[[], bool], on_call: Callable[[int, str], None],
                 on_wish: Callable[[str], None], on_trouble: Callable[[str], None] = lambda why: None,
                 on_notice: Callable[[], None] = lambda: None, echo: "Echo | None" = None,
                 on_hold: Callable[[bool], None] = lambda on: None, on_level: Callable[[float], None] = lambda level: None) -> None:
        """on_call gets the place in the sound where somebody began to talk to us, which goes to Ears.listen(), and what they
        want as far as they have said it. on_wish gets the words when we only noticed at the end that they were for us.
        on_notice comes first of all, when something sounded like our name and we don't know yet whether it was. While busy()
        it doesn't pay attention: somebody else is listening already, or it is a voice of Windows. With our own voice, echo
        knows what that sounds like, so our name can be heard over it; on_hold stops the voice as soon as something sounds
        like that, and lets it go on if it was nothing. on_level gets how loud it is, 0 to 1, for as long as words count
        without our name. All of these are called on threads of their own."""
        self._ear, self._busy, self._on_call, self._on_wish = ear, busy, on_call, on_wish
        self._on_trouble, self._on_notice = on_trouble, on_notice
        self._echo, self._on_hold, self._on_level = echo, on_hold, on_level
        self._over = threading.Event()
        self._follow_until, self._anything = 0.0, False
        self._spotter: _Spotter | None = None
        threading.Thread(target=self._run, name="wake", daemon=True).start()

    def close(self) -> None:
        self._over.set()

    def follow(self, seconds: float, anything: bool = False) -> None:
        """We are doing something for somebody, so for so long they may go on without saying the name again. It has to sound
        like it is for us, unless anything counts, because we have asked them something."""
        self._follow_until, self._anything = time.monotonic() + seconds, anything

    def _run(self) -> None:
        said, wait = "", 2.0
        while not self._over.is_set():
            began, worked = time.monotonic(), False
            try:
                self._spotter = self._spotter or _Spotter()
                if self._echo and self._echo.spotter is None:
                    self._echo.spotter = _Spotter(self._spotter)
                self._ear.load()
                self._attend()
                worked = True                           # something was plugged in or pulled out
            except EarsError as problem:
                if str(problem) != said:
                    said = str(problem)
                    log.info("can't wait for my name: %s", said)
                    self._on_trouble(said)
            except Exception:
                log.exception("waiting for my name failed")
            if time.monotonic() - began > 60:
                wait = 1.0                              # it went well for a while, so this is something new
            wait = 0.3 if worked else min(wait * 2, 60.0)           # another program has it, or there is none
            self._over.wait(wait)

    def _attend(self) -> None:
        """Pay attention until it's over, or until something about the microphones has changed."""
        import queue
        take = ears._Take()
        opening = ears._AUDIO.worker.do(lambda: ears._AUDIO.open(self._ear.microphone, take))
        attention, cut, quiet_until = _Attention(self._ear.detector(), self._spotter), ears._Frames(take), 0.0
        chat, shown = _Chat(self, attention), False
        plugged, looked, heard, place = ears._plugged_in(), time.monotonic(), time.monotonic(), 0
        try:
            opening.result(20)
            while not self._over.is_set():
                now = time.monotonic()
                if now - looked > 2.0:
                    looked = now
                    if ears.changes_show() and ears._plugged_in() != plugged:
                        return
                try:
                    block = take.blocks.get(timeout=0.25)
                except queue.Empty:
                    if now - heard > 5.0:
                        raise EarsError(ears.STUCK) from None
                    continue
                if block is None:
                    return
                heard = now
                follows = now < self._follow_until
                for frame in cut.feed(block):
                    place += 1
                    if now < quiet_until or self._busy():
                        attention.rest()
                        chat.rest()
                        continue
                    wish = self._hear(attention, chat, frame, take.clock(place), follows)
                    if wish is None:
                        continue
                    words, complete, over_us = wish
                    if complete:
                        self._on_wish(words)
                    else:
                        here, sound = round(take.began + place * FRAME * take.rate / RATE), attention.sound(attention.name_at if over_us else 0.0)
                        since = here - round(len(sound) * take.rate / RATE)
                        self._ear.past = (since, here, sound) if over_us else None
                        self._on_call(since, words)
                    attention.rest()
                    chat.done()
                    quiet_until = time.monotonic() + (0.5 if complete else 1.0)         # until busy() knows
                if follows or shown:
                    shown = follows and not (self._echo and self._echo.around)
                    self._on_level(attention.level if shown else 0.0)
        finally:
            take.over.set()
            ears._AUDIO.worker.do(lambda: ears._AUDIO.close(take))

    def _hear(self, attention: "_Attention", chat: "_Chat", frame: "np.ndarray", clock: float, follows: bool) -> tuple[str, bool, bool] | None:
        """One frame of sound. When it turns out that somebody wants something: what, whether that is all of it, and whether we
        were talking meanwhile."""
        ours = self._echo is not None and self._echo.around
        if ours:
            what = attention.feed(self._echo.clean(frame, clock))
            words = chat.feed(what, follows)
        else:
            self._echo and self._echo.rest()
            chat.rest()
            what = attention.feed(frame)
            words = self._call(attention) if what == "name" else self._wish(attention) if what == "end" else None
        return None if words is None else (words, bool(what == "end" and words), ours)

    def _call(self, attention: "_Attention") -> str | None:
        """It sounded like our name. Was it, and did it come first? Then this is what they want, as far as they have said it."""
        if attention.lead > EARLY:
            return None
        self._on_notice()
        text = self._words(attention, hurry=True)           # if that's no use, the end of the sentence will tell
        yes = address.called(text, attention.lead)
        log.info("somebody said something like my name, %s", "and meant me" if yes else "but not to me, it seems")
        return (address.words_for_us(text) or "") if yes else None

    def _wish(self, attention: "_Attention") -> str | None:
        """Somebody has finished. Did they mean us after all: "open Spotify, Sky", or a follow-up?"""
        follows = attention.began_at < self._follow_until and attention.talked >= (5 if self._anything else 8)
        if not follows and not attention.named or attention.length > LONG:
            return None
        text = self._words(attention)
        words = address.words_for_us(text)
        if words is None and follows and (self._anything and text or address.goes_on(text) or tongues.goes_on(text, getattr(self._ear, "language", "en"))):
            words = text
        return words

    def _words(self, attention: "_Attention", hurry: bool = False, since: float = 0.0) -> str:
        job = self._ear.understand(attention.sound(since), self._over, hurry)
        return job.result() if ears._wait(job, self._over) else ""


class _Chat:
    """Somebody may want something while we are talking. As soon as it sounds like that we stop in the middle of the word, because
    then they can be heard, and people wait for that. If it was nothing we go on."""

    def __init__(self, wake: Wake, attention: "_Attention") -> None:
        self._wake, self._attention = wake, attention
        self._waits = ""            # "name" to hear whether it was our name, "end" until they have finished
        self._check = 0
        self._since = 0.0

    def rest(self) -> None:
        """Nobody talks any more, or somebody else listens."""
        if self._waits:
            self._go_on()

    def done(self) -> None:
        """They got through, and what happens to our sentence isn't our business."""
        self._waits = ""

    def _hold(self, what: str) -> None:
        self._waits, self._since = what, time.monotonic()
        self._wake._on_hold(True)

    def _go_on(self) -> None:
        self._waits = ""
        self._attention.named = False
        self._wake._on_hold(False)

    def feed(self, what: str, follows: bool) -> str | None:
        """What they want, "" when they only called, None when it's nothing or we don't know yet. what comes from _Attention.feed()."""
        wake, attention, echo = self._wake, self._attention, self._wake._echo
        if not self._waits:
            if what == "name" and (echo.ours or echo.says_it):
                attention.named = False             # that was us
            elif what == "name":
                self._hold("name")
                self._check = attention.length + MORE
            elif follows and attention.talked == 8 and echo.heard is False:
                self._hold("end")                   # with headphones on, this can only be somebody
            return None
        if self._waits == "name" and (what == "end" or attention.length >= self._check):
            text = wake._words(attention, hurry=what != "end", since=attention.name_at)
            yes = address.called(text)
            log.info("somebody said something like my name while I was talking, %s", "and meant me" if yes else "but it wasn't that" if text else "I think")
            if yes:
                return address.words_for_us(text) or ""
            if text or what == "end":
                self._go_on()
            else:
                self._waits = "end"
        elif self._waits == "end" and what == "end":
            words = wake._wish(attention)
            if words is None:
                self._go_on()
            return words
        elif time.monotonic() - self._since > PATIENCE:
            self._go_on()
        return None


class _Attention:
    """Follows somebody talking, one frame of sound at a time. Knows nothing about threads and clocks, apart from when they
    began."""

    def __init__(self, detector: Any, spotter: Any) -> None:
        self._detector, self._spotter = detector, spotter
        self._meter = ears._Meter()
        self._recent: deque["np.ndarray"] = deque(maxlen=LONG + BEFORE)
        self.rest()

    def rest(self) -> None:
        """Whatever was going on is over, and what comes next has nothing to do with it."""
        self._recent.clear()
        self._talking = self.named = False      # somebody talks; and something in it sounded like our name
        self.length = self.talked = self._quiet = 0     # frames: since they began, with a voice in them, and since the last of those
        self.lead = 0.0                         # seconds they talked before it
        self.name_at = 0.0                      # and before the last thing that sounded like it
        self.began_at = self.level = 0.0

    def sound(self, since: float = 0.0) -> "np.ndarray":
        """All of it, from a moment before the first word, or before the one that came so many seconds later."""
        import numpy as np
        skip = max(round((since - 0.3) * RATE / FRAME), 0)
        return np.concatenate(list(self._recent)[-max(self.length - skip, 1):])

    def feed(self, frame: "np.ndarray") -> str:
        """"name" when this sounded like our name, "end" when somebody has finished a sentence, "" for anything else."""
        self.level = self._meter.feed(frame)
        likely = self._detector.speech(frame, self._meter.loudness, self._meter.room)
        self._recent.append(frame)
        if self._talking:
            self.length += 1
        elif likely < 0.5:
            return ""
        else:
            self._talking, self.named, self.talked, self.began_at = True, False, 0, time.monotonic()
            self.length = self._early = min(BEFORE, len(self._recent))
            self._again = 0
            self._spotter.reset()
            for old in list(self._recent)[-self.length:-1]:
                self._spotter.feed(old)
        speech = likely >= 0.35
        self.talked, self._quiet = self.talked + speech, 0 if speech else self._quiet + 1
        if self._quiet >= GAP:
            self._talking = False
            return "end"
        if self._spotter.feed(frame) > LIKE and self.length > self._again:      # one word can echo for a moment
            self.name_at = self._spotter.since
            if not self.named:
                self.lead = self._spotter.since - self._early * FRAME / RATE
            self.named, self._again = True, self.length + round(0.8 * RATE / FRAME)
            return "name"
        return ""


class _Spotter:
    """Hears "sky". Made from a model by the k2-fsa project that can look for any English word (Apache 2.0, trained on GigaSpeech);
    sky.npz holds what it needs to know about ours: the three pieces the word is made of, and what it expects after each.
    """

    FOLDER = Path(__file__).with_name("name")
    WIDE, STEP = 45, 32         # hundredths of a second it looks at, and by how much it moves on

    def __init__(self, like: "_Spotter | None" = None) -> None:
        """like is another one, to share the model with."""
        import numpy as np
        if like:
            self.__dict__.update(like.__dict__)
            self.reset()
            return
        import onnxruntime
        onnxruntime.disable_telemetry_events()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.log_severity_level = 3
        # As bytes, because a path with an accent in it is more than some of these libraries can take.
        self._listen, self._match = (onnxruntime.InferenceSession((self.FOLDER / name).read_bytes(), options, providers=["CPUExecutionProvider"])
                                     for name in ("encoder.onnx", "joiner.onnx"))
        with np.load(self.FOLDER / "sky.npz") as name:
            self._pieces, self._before = [int(piece) for piece in name["tokens"]], name["before"]
        self._blank_memory = {entry.name: np.zeros([1 if side == "N" else side for side in entry.shape], "int64" if "int64" in entry.type else "float32")
                              for entry in self._listen.get_inputs() if entry.name != "x"}
        self._names = [entry.name.removeprefix("new_") for entry in self._listen.get_outputs()][1:]
        self.reset()

    def reset(self) -> None:
        import numpy as np
        self._memory, self._features = self._blank_memory, np.zeros((0, 80), "float32")
        self._mel = _Mel()
        self._now = 0
        self._ways = [(-math.inf, 0)] * len(self._pieces)       # for each piece: how likely it was said by now, and since when
        self.since = 0.0                                        # where the word began, in seconds after the reset

    def feed(self, frame: "np.ndarray") -> float:
        """How sure it is that the word has just ended: 0 is certain, and it goes down from there."""
        import numpy as np
        self._features = np.concatenate([self._features, self._mel.feed(frame)])
        best = -math.inf, 0
        while len(self._features) >= self.WIDE:
            heard, *memory = self._listen.run(None, {"x": self._features[None, :self.WIDE], **self._memory})
            self._memory, self._features = dict(zip(self._names, memory)), self._features[self.STEP:]
            moments, pieces = len(heard[0]), len(self._pieces)
            scores = self._match.run(None, {"encoder_out": np.repeat(heard[0], pieces, 0), "decoder_out": np.tile(self._before, (moments, 1))})[0]
            scores = scores - scores.max(-1, keepdims=True)
            scores = (scores - np.log(np.exp(scores).sum(-1, keepdims=True))).reshape(moments, pieces, -1)
            best = max(best, *(self._step(moment) for moment in scores.tolist()))
        if best[0] > LIKE:
            self.since = best[1] * 0.04
            self._ways = [(-math.inf, 0)] * len(self._pieces)       # once is enough
        return best[0]

    def _step(self, scores: list[list[float]]) -> tuple[float, int]:
        """40 ms on: every piece either comes now, or came earlier and nothing followed. How likely is all of the word?"""
        self._now += 1
        ways, last = [], len(self._pieces) - 1
        for n, piece in enumerate(self._pieces):
            before, since = self._ways[n - 1] if n else (0.0, self._now)
            comes = before + scores[n][piece], since
            stays = (self._ways[n][0] + scores[n + 1][0], self._ways[n][1]) if n < last else (-math.inf, 0)
            way = max(comes, stays)
            ways.append(way if self._now - way[1] < 30 else (-math.inf, 0))     # nobody takes longer than that for it
        self._ways = ways
        return ways[-1]


class _Mel:
    """What the model hears with: how loud each of 80 pitches is, 100 times a second, the way Kaldi works it out."""

    def __init__(self) -> None:
        import numpy as np
        self._window, self._bands = _mel_tables()
        self._left = np.zeros(120, "float32")

    def feed(self, sound: "np.ndarray") -> "np.ndarray":
        import numpy as np
        sound = np.concatenate([self._left, sound])
        count = (len(sound) - 400) // 160 + 1
        if count <= 0:
            self._left = sound
            return np.zeros((0, 80), "float32")
        self._left = sound[count * 160:]
        parts = np.lib.stride_tricks.sliding_window_view(sound, 400)[::160][:count]
        parts = parts - parts.mean(axis=1, keepdims=True)
        parts = np.concatenate([parts[:, :1] * 0.03, parts[:, 1:] - 0.97 * parts[:, :-1]], axis=1) * self._window
        power = np.abs(np.fft.rfft(parts, 512)[:, :256]) ** 2
        return np.log(np.maximum(power @ self._bands.T, 1.1920929e-07)).astype("float32")


def _mel_tables() -> tuple["np.ndarray", "np.ndarray"]:
    if not _TABLES:
        import numpy as np
        window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85
        low, high = (1127 * np.log(1 + pitch / 700) for pitch in (20.0, RATE / 2 - 400))
        edges = low + np.arange(82) * (high - low) / 81
        at = 1127 * np.log(1 + np.arange(256) * RATE / 512 / 700)
        up = (at - edges[:80, None]) / (edges[1:81] - edges[:80])[:, None]
        down = (edges[2:, None] - at) / (edges[2:] - edges[1:81])[:, None]
        _TABLES.extend((window, np.maximum(np.minimum(up, down), 0)))
    return _TABLES[0], _TABLES[1]


_TABLES: list = []
