"""Speech to text, all on this PC. The microphone is open only while `listen` runs, or as long as wake.py waits for its
name, and nothing it hears is written to disk.

Stopping has to be instant, but opening a Bluetooth headset, loading a speech model or a stalled download can take seconds.
So each of those has a thread of its own, and whoever called simply stops waiting for it.
"""
from __future__ import annotations

import contextlib
import ctypes
import errno
import hashlib
import importlib.util
import logging
import math
import os
import queue
import re
import shutil
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import HOME
from . import address, tongues

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)

RATE = 16000            # what the speech model wants
FRAME = 512             # what the speech detector wants: 32 ms, so about 30 levels a second
QUIET = -90.0           # decibels; 0 is as loud as it gets
PATIENCE = 6.0          # seconds of nothing before giving up
BREATH = 0.42           # after this much silence it starts to work out what was said, still listening
PAUSE = 0.75            # and after this much the person is done, unless it sounds unfinished
THINKING = 1.5          # then they get this long to go on
CERTAIN = 1.1           # and this long after a yes, which can't be taken back: "send... to the DM, not the channel"
MEMORY = 12.0           # seconds of sound an open microphone remembers, for whoever starts listening a moment late

# Name: where it is on Hugging Face, and about how many megabytes it is.
MODELS = {
    "tiny.en": ("Systran/faster-whisper-tiny.en", 80),
    "base.en": ("Systran/faster-whisper-base.en", 150),
    "small.en": ("Systran/faster-whisper-small.en", 480),
    "medium.en": ("Systran/faster-whisper-medium.en", 1530),
    "base": ("Systran/faster-whisper-base", 150),
    "small": ("Systran/faster-whisper-small", 480),
    "turbo": ("mobiuslabsgmbh/faster-whisper-large-v3-turbo", 1620),
}

NO_MICROPHONE = "I can't find a microphone. Plug one in and try again, or just type."
BLOCKED = ('Windows is keeping the microphone from me. Open Windows Settings, search for "microphone privacy", and turn on '
           "microphone access, for desktop apps too.")
BUSY = "Another program has the microphone to itself. Close it and try again."
NO_SOUND_SERVICE = "Windows' sound service isn't running. Restarting the PC usually fixes that."
GONE = "The microphone went away while you were talking. Plug it back in and say it again."
STUCK = "The microphone isn't answering. Unplug it and plug it back in, or choose another one in Settings."
OFFLINE = "I can't reach Hugging Face, where the {} lives. Check your internet connection and try again."
CUT_OFF = "The download keeps getting cut off. Try again later; it carries on where it stopped."


class EarsError(Exception):
    """Voice can't work right now. The message is a plain sentence that says what to do about it."""


class Ears:
    def __init__(self, model: str = "small.en", microphone: str = "", folder: Path = HOME / "models", language: str = "en") -> None:
        self.model = model if model in MODELS else "small.en"
        self.language = language if language in tongues.TONGUES else "en"
        if self.language != "en" and self.model.endswith(".en"):
            self.model = many if (many := self.model.removesuffix(".en")) in MODELS else "small"
        self.microphone = microphone            # one of microphones(), or "" for the one Windows uses
        self._folder = Path(folder) / self.model
        self._whisper: Any = None
        self._quick: Any = None
        self._detector: Any = None
        self._thinking = _Worker("speech model")
        self.place: int | None = None           # where in the sound of the microphone the last listen() stopped
        self.past: tuple[int, int, Any] | None = None       # from here to there it sounded like this, without our own voice in it
        missing = [name for name in ("numpy", "sounddevice", "faster_whisper") if not importlib.util.find_spec(name)]
        self.trouble = f"Voice is off, because {missing[0]} is missing from this copy of Sky." if missing else ""

    # --- the microphone ---

    def microphones(self) -> list[str]:
        """Microphones by the names Windows shows, the default one first. Empty when there are none or sound is broken."""
        try:
            return _AUDIO.worker.do(_AUDIO.names).result(10)
        except Exception as problem:
            log.info("no microphones: %s", problem)
            return []

    def loudest(self, cancel: threading.Event, seconds: float = 1.0) -> float:
        """Open the microphone for a moment and return how loud it got, in decibels: 0 is as loud as it gets, and QUIET means
        there was no sound at all, not even hiss. For the check-up."""
        if self.trouble:
            raise EarsError(self.trouble)
        take, loudest, got = _Take(), QUIET, 0.0
        opening = _AUDIO.worker.do(lambda: _AUDIO.open(self.microphone, take))
        until = time.monotonic() + 10
        try:
            while got < seconds and not cancel.is_set():
                if opening.done():
                    opening.result()
                try:
                    block = take.blocks.get(timeout=0.03)
                except queue.Empty:
                    if time.monotonic() > until:
                        raise EarsError(STUCK) from None
                    continue
                if block is None:
                    raise EarsError(GONE)
                got += len(block) / take.rate
                loudest = max(loudest, 10 * math.log10(max(float(block.var()), 1e-9)))
        finally:
            take.over.set()
            _AUDIO.worker.do(lambda: _AUDIO.close(take))
        return loudest

    # --- the model ---

    def installed(self) -> bool:
        return all((self._folder / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")) \
            and any(self._folder.glob("vocabulary.*"))

    def download_size(self) -> str:
        size = MODELS[self.model][1]
        return f"about {size} MB" if size < 1000 else f"about {size / 1000:.1f} GB"

    def download(self, on_progress: Callable[[float], None], cancel: threading.Event) -> None:
        """Fetch the model. Blocks until it's there or cancelled; next time it carries on where it stopped.
        `on_progress` gets numbers from 0 to 1, on another thread than the caller's."""
        fetch(*MODELS[self.model], self._folder, SPEECH_FILES, "speech model", on_progress, cancel)

    @property
    def loaded(self) -> bool:
        return self._whisper is not None

    def load(self) -> None:
        """Get the model ready, so that the first words come back faster. Takes a few seconds; `listen` does it by itself."""
        self._thinking.do(self._load).result()

    def _load(self) -> None:
        self._load_detector()
        if self._whisper is not None:
            return
        if not self.installed():
            raise EarsError("The speech model isn't on this PC yet. Turn on voice in Settings to download it.")
        started = time.monotonic()
        whisper = self._import("faster_whisper").WhisperModel
        options = {"device": "cpu", "compute_type": "int8", "cpu_threads": _threads()}
        try:
            try:
                self._whisper = whisper(str(self._folder), **options)
            except RuntimeError:
                if str(self._folder).isascii():
                    raise
                # Outside Sky.exe the model's C++ code can't open a path with an accent in it. Python can.
                files = {path.name: path.read_bytes() for path in self._folder.iterdir() if path.suffix != ".part"}
                self._whisper = whisper(self.model, files=files, **options)
        except Exception as problem:
            log.warning("the speech model won't load: %s", problem)
            if "incomplete" in str(problem) or "model binary version" in str(problem):
                (self._folder / "model.bin").replace(self._folder / "model.bin.part")       # so it's fetched again
                raise EarsError("The speech model is damaged. Download it again in Settings.") from problem
            raise EarsError(f"The speech model won't start ({problem}). Close a few programs and try again.") from problem
        try:
            self._quick = _Quick(self._whisper, self.language)
        except Exception as problem:            # then it only takes longer
            log.warning("no short cut for the speech model: %s", problem)
        log.info("speech model ready in %.1f s", time.monotonic() - started)

    def _load_detector(self) -> None:
        """Silero VAD, which comes with faster-whisper. If it won't work, judging by loudness still does."""
        if self._detector is None:
            try:
                self._detector = _Silero(self._import)
            except Exception as problem:
                log.warning("no speech detector, going by loudness: %s", problem)
                self._detector = _Loudness

    def _import(self, name: str) -> Any:
        try:
            return importlib.import_module(name)
        except Exception as problem:            # a missing DLL can surface as nearly anything
            log.warning("%s won't load: %s", name, problem)
            self.trouble = f"Voice is off, because a part of it won't load ({name})."
            raise EarsError(self.trouble) from problem

    # --- listening ---

    def on_and_on(self, on_level: Callable[[float], None], cancel: threading.Event, enough: threading.Event, silence: float,
                  since: int | None = None) -> "Iterator[str]":
        """One sentence after the other, for somebody who dictates. Nothing gets lost in between, because the microphone stays open.
        It's over when it's cancelled, when it's enough (then what they are just saying still comes), or after so much silence."""
        take, last = _Take(), time.monotonic()
        _AUDIO.worker.do(lambda: _AUDIO.open(self.microphone, take))
        try:
            while not cancel.is_set() and time.monotonic() - last < silence:
                text = self.listen(on_level, cancel, since=since, enough=enough, raw=True)
                since, self.past = self.place, None
                with contextlib.suppress(queue.Empty):          # we only hold the door open
                    while True:
                        take.blocks.get_nowait()
                if text:
                    last = time.monotonic()
                    yield text
                if enough.is_set():
                    return
        finally:
            take.over.set()
            _AUDIO.worker.do(lambda: _AUDIO.close(take))

    def listen(self, on_level: Callable[[float], None], cancel: threading.Event, max_seconds: float = 30, since: int | None = None,
               button: str = "", enough: threading.Event | None = None, raw: bool = False) -> str:
        """Record until the person has finished talking and return what they said.

        "" when they said nothing or it was cancelled. `on_level` gets the loudness from 0 to 1, about 30 times a second,
        starting when the microphone is really open. `since` is where they began, when wake.py had the microphone open
        already. `button` is the yes button of a question that is open, like "Send it", because it is easier to hear what one
        expects. When it's `enough` they won't say more than that. `raw` is every word as it was said, where "stop" and the like
        otherwise come in English, whatever they speak. Raises EarsError when the microphone won't play along."""
        if self.trouble:
            raise EarsError(self.trouble)
        if not self.loaded and not self.installed():
            raise EarsError("The speech model isn't on this PC yet. Turn on voice in Settings to download it.")
        loading = self._thinking.do(self._load)         # done at once if it's ready; if not, we record meanwhile
        past, self.past = self.past, None
        since, before = (past[1], past[2]) if past and past[0] == since else (since, None)
        take = _Take(since)
        opening = _AUDIO.worker.do(lambda: _AUDIO.open(self.microphone, take))
        try:
            return self._record(take, opening, loading, on_level, cancel, max_seconds, button, before, enough or threading.Event(), raw)
        finally:
            take.over.set()
            _AUDIO.worker.do(lambda: _AUDIO.close(take))
            on_level(0.0)

    def _record(self, take: "_Take", opening: Future, loading: Future, on_level: Callable[[float], None],
                cancel: threading.Event, max_seconds: float, button: str, before: "np.ndarray | None", enough: threading.Event, raw: bool = False) -> str:
        """Listen, and work out what was said as soon as there is a pause. If they go on talking, that was for nothing;
        if not, the words are there by the time it's clear that they are done."""
        import numpy as np
        meter, judge = _Meter(), _Judge()
        cut = _Frames(take)
        frames: list[np.ndarray] = [] if before is None else [before[at:at + FRAME] for at in range(0, len(before) // FRAME * FRAME, FRAME)]
        loudness: list[tuple[float, float]] = [(meter.feed(frame), (meter.loudness, meter.room))[1] for frame in frames]
        earlier = len(frames)
        detector = None
        draft: _Draft | None = None
        deadline = time.monotonic() + 10                # a Bluetooth headset may need most of that to wake up
        limit = math.ceil(max_seconds * RATE / FRAME)
        try:
            while not judge.hopeless:
                if cancel.is_set():
                    return ""
                if opening.done():
                    opening.result()                    # raises if the microphone wouldn't open
                if loading.done():
                    loading.result()
                if enough.is_set():
                    limit = min(limit, len(frames))
                if len(frames) < limit:
                    try:
                        block = take.blocks.get(timeout=0.03)
                    except queue.Empty:
                        if time.monotonic() > deadline:
                            raise EarsError(GONE if frames else STUCK) from None
                        block = np.zeros((0, 1), "float32")
                    if block is None:
                        raise EarsError(GONE)
                    if len(block):
                        deadline = time.monotonic() + 2
                        for frame in cut.feed(block)[:limit - len(frames)]:
                            frames.append(frame)
                            on_level(meter.feed(frame))
                            loudness.append((meter.loudness, meter.room))
                elif detector is None or draft:
                    time.sleep(0.03)                    # that's all we'll record; now it depends on the others
                if detector is None and self._detector is not None:
                    detector = self._detector()
                while detector is not None and judge.count < len(frames):
                    if judge.count % 32 == 0 and cancel.is_set():
                        return ""
                    volume, room = loudness[judge.count]
                    judge.feed(detector.speech(frames[judge.count], volume, room), volume)
                    if draft and judge.last != draft.last:
                        draft = draft.forget()          # they weren't done
                    if judge.enough(BREATH) or judge.hopeless:
                        break
                full = judge.count >= limit
                if draft is None and judge.talking and (full or judge.enough(BREATH)):
                    likely = "" if not button else address.expected(button) if self.language == "en" else tongues.expected(self.language)
                    draft = _Draft(self, judge, frames, likely, raw)
                if draft and draft.job.done():
                    text = draft.job.result()
                    pause = THINKING if address.unfinished(text) else CERTAIN if button and address.reply(text, button).kind == "yes" else PAUSE
                    if full or judge.enough(pause):
                        return text
                elif full and not judge.talking:
                    break
        finally:
            draft and draft.forget()
            self.place = take.began + round(max(judge.count - earlier, 0) * FRAME * take.rate / RATE)
        if frames and not any(frame.any() for frame in frames) and _blocked_by_windows():
            raise EarsError(BLOCKED)                    # some versions of Windows hand out silence instead of an error
        return ""

    def detector(self) -> Any:
        """Something that tells speech from other sounds, fresh for one listener."""
        self._thinking.do(self._load_detector).result()
        return self._detector()

    def understand(self, sound: "np.ndarray", unwanted: threading.Event, hurry: bool = False, hint: str = "", raw: bool = False) -> Future:
        """What is said in a recording, worked out on the thread that does the thinking. In a hurry it says "" to what it
        doesn't understand at once. The hint has words in it that are likely."""
        return self._thinking.do(lambda: self._transcribe(sound, unwanted, hurry, hint) if raw else tongues.english(self._transcribe(sound, unwanted, hurry, hint), self.language))

    def _transcribe(self, sound: "np.ndarray", unwanted: threading.Event, hurry: bool = False, hint: str = "") -> str:
        if unwanted.is_set():
            return ""
        self._load()
        started = time.monotonic()
        quick = self._quick(sound, hint) if self._quick else None
        if quick is not None:
            log.info("transcribed %.1f s of speech in %.2f s", len(sound) / RATE, time.monotonic() - started)
            return clean(*quick)
        if hurry and self._quick:
            return ""
        segments, _ = self._whisper.transcribe(
            sound, language=self.language, beam_size=5, temperature=[0.0, 0.4],
            condition_on_previous_text=False, without_timestamps=True, initial_prompt=hint.strip() or None)
        words, doubtful = [], False
        for segment in segments:
            if unwanted.is_set():
                return ""
            if segment.no_speech_prob > 0.6 and segment.avg_logprob < -0.5 or segment.compression_ratio > 2.4:
                continue                                # it heard nothing, or got stuck repeating itself
            doubtful |= segment.no_speech_prob > 0.35 or segment.avg_logprob < -0.9
            words.append(segment.text)
        log.info("transcribed %.1f s of speech in %.1f s, the long way", len(sound) / RATE, time.monotonic() - started)
        return clean("".join(words), doubtful)


class _Draft:
    """What was said so far, being worked out while the microphone is still open."""

    def __init__(self, ears: Ears, judge: "_Judge", frames: "list[np.ndarray]", hint: str = "", raw: bool = False) -> None:
        import numpy as np
        before, after = round(0.35 * RATE / FRAME), round(0.3 * RATE / FRAME)
        self.last, self._unwanted = judge.last, threading.Event()
        sound = np.concatenate(frames[max(judge.first - before, 0):judge.last + 1 + after])
        self.job = ears.understand(sound, self._unwanted, hint=hint, raw=raw)

    def forget(self) -> None:
        self._unwanted.set()


class _Quick:
    """Whisper listens to 30 seconds at a time and fills up what is missing with silence, which takes most of its time. Here it
    only gets what there is and a few seconds of room, and that makes it several times as fast. A line that has our name in it
    goes first, so it knows how that is spelled. None when the result looks odd; then the long way has to do."""

    LEAST, ROOM, MOST = 15.0, 4.0, 24.0         # seconds. With less it is quicker still, but starts to leave out sentences

    def __init__(self, whisper: Any, language: str = "en") -> None:
        from faster_whisper.tokenizer import Tokenizer
        self._whisper, self._hint = whisper, tongues.TONGUES[language].hint
        self._words = Tokenizer(whisper.hf_tokenizer, whisper.model.is_multilingual, task="transcribe", language=language)

    def __call__(self, sound: "np.ndarray", hint: str = "") -> tuple[str, bool] | None:
        import ctranslate2
        import numpy as np
        import zlib
        seconds, words = len(sound) / RATE, self._words
        if seconds > self.MOST:
            return None
        features = self._whisper.feature_extractor(sound, padding=0)        # 100 a second
        wide = round(max(seconds + self.ROOM, self.LEAST) * 100)
        features = np.pad(features, ((0, 0), (0, max(wide - features.shape[1], 0))), constant_values=features.min())[:, :wide]
        model = self._whisper.model
        seen = model.encode(ctranslate2.StorageView.from_array(np.ascontiguousarray(features[None], dtype="float32")))
        start = words.sot_sequence
        before = [words.sot_prev, *words.encode(self._hint + hint)]
        most = 24 + round(seconds * 9)          # nobody says more than that
        found = model.generate(seen, [[*before, *start, words.no_timestamps]], beam_size=1, max_length=most + len(before) + len(start) + 1,
                               return_scores=True, return_no_speech_prob=True)[0]
        tokens = [t for t in found.sequences_ids[0] if t < words.eot]
        text, sure, silent = words.decode(tokens), found.scores[0], found.no_speech_prob
        squeezed = text.encode()
        if (len(tokens) >= most - 1 or sure < -1.0 or len(squeezed) / len(zlib.compress(squeezed)) > 2.0
                or silent < 0.6 and len(text) < 6 * (seconds - 2.0)):       # that many seconds, and so few words?
            return None
        return ("", True) if silent > 0.6 and sure < -0.5 else (text, silent > 0.35 or sure < -0.9)


# What Whisper writes when it hears a fan, a cough or some music. It learned from subtitles, hence the manners.
_INVENTED = re.compile(
    r"(thanks?|thank you)( (so|very) much)?( \w+)? for (watching|listening|viewing)\b.*"
    r"|(please )?(like|subscribe|like and subscribe)|.*\bsubscribe to (my|the|our|this) channel\b.*"
    r"|(sub)?titles?( \w+)? by .*|subtitling by .*|captions?( \w+)? by .*|transcri(bed|ption|pts?) by .*|.*\bamara ?org\b.*"
    r"|(ill )?see you( guys)?( in the)? next (time|video|one).*|продолжение следует.*|ご視聴.*"
    r"|(untertitel(ung)?|sous-titres|sottotitoli|legendas|subtítulos|ondertiteling|ondertiteld|napisy|textning|undertexter|(danske )?(under)?tekster|teksting)( \w+)? (der|des|von|im auftrag|by|réalisés|par|creati|di|a cura|pela|por|door|stworzone|av|af|från)\b.*"
    r"|(vielen dank|danke) fürs? (zuschauen|zusehen|zuhören).*|bis zum nächsten mal|(gracias por ver|suscríbe).*|merci d(avoir|e votre) (regardé|écouté|attention|visionnage).*|abonnez-vous.*"
    r"|grazie per (aver|la visione).*|obrigad[oa] por assistir.*|bedankt voor het kijken.*|dzięk(i|uję) za (oglądanie|uwagę).*|ta(ck|k|kk) (för|for) (att|at|visningen|ani) .*"
    r"|you|the|so|i|a|oh|ah|uh+|um+|h+m+|m+|mhm|uh huh")


def clean(text: str, doubtful: bool = False) -> str:
    """The transcript without sound effects, stray spaces and things nobody said."""
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|<\|[^|]*\|>|[♪♫]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip().removeprefix("- ").removeprefix(">> ").strip()
    bare = re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", "", text.lower())).strip(" -")
    words = bare.split()
    if not words or _INVENTED.fullmatch(bare) or len(words) > 3 and len(set(words)) == 1:
        return ""
    if doubtful and len(words) <= 2 and not bare.endswith("dance"):
        return ""               # a cough mustn't turn into "yeah" while a question is open
    return text


def _threads() -> int:
    """A third of the processor at most, so a game in front keeps the rest."""
    return min(max((os.cpu_count() or 4) // 3, 2), 6)


class _Worker:
    """A thread that does one job after the other. Nobody has to wait for it, and it never keeps the program open. After a
    minute with nothing to do it goes away until the next job, unless it's told to `stay`."""

    def __init__(self, name: str, stay: bool = False) -> None:
        self._name, self._idle = name, None if stay else 60
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._started = False

    def do(self, job: Callable[[], Any]) -> Future:
        future: Future = Future()
        with self._lock:
            if not self._started:
                threading.Thread(target=self._run, name=self._name, daemon=True).start()
                self._started = True
            self._jobs.put((job, future))
        return future

    def _run(self) -> None:
        while True:
            try:
                job, future = self._jobs.get(timeout=self._idle)
            except queue.Empty:
                with self._lock:
                    if self._jobs.empty():
                        self._started = False
                        return
                continue
            try:
                future.set_result(job())
            except BaseException as problem:
                future.set_exception(problem)
            del job, future             # they hold on to the recording


def _wait(job: Future, cancel: threading.Event) -> bool:
    """Wait for a job, but not a moment longer than the user wants to. Whether it was finished."""
    while not job.done():
        if cancel.wait(0.03):
            return False
    return not cancel.is_set()


# --- recording ---

class _Take:
    """One recording on its way from PortAudio to whoever listens. It can start in the past, at a place in the sound of a
    microphone that is open already."""

    def __init__(self, since: int | None = None) -> None:
        self.blocks: queue.SimpleQueue = queue.SimpleQueue()    # arrays of frames x channels, None when it broke off
        self.rate = RATE
        self.since = since
        self.began = 0                                          # where in the sound of the microphone it starts
        self.over = threading.Event()                           # nobody wants it any more
        self.source: _Source | None = None

    def clock(self, frames: int) -> float:
        """When the last of so many frames was recorded. A little late, but always by as much."""
        return (self.source.origin if self.source else time.monotonic()) + (self.began + frames * FRAME * self.rate / RATE) / self.rate


class _Source:
    """An open microphone. Several can listen to it at once, and it remembers the last few seconds."""

    def __init__(self, microphone: str) -> None:
        self.microphone, self.rate, self.ended = microphone, RATE, False
        self.stream: Any = None
        self.takes: list[_Take] = []
        self._past: deque = deque()
        self._length = self._total = 0                          # how much it remembers, and how much there was in all
        self.origin = math.inf                                  # when it began, going by the block that took the least time to get here
        self._lock = threading.Lock()

    def heard(self, block: "np.ndarray", _frames: int = 0, _time: Any = None, _status: Any = None) -> None:
        block = block.copy()
        with self._lock:
            self._past.append(block)
            self._length += len(block)
            self._total += len(block)
            seconds = len(block) / self.rate                    # its clock and ours don't run at quite the same speed
            self.origin = min(self.origin + 3e-4 * seconds, time.monotonic() - self._total / self.rate)
            while self._length - len(self._past[0]) > MEMORY * self.rate:
                self._length -= len(self._past.popleft())
            for take in self.takes:
                take.blocks.put(block)

    def finished(self) -> None:
        with self._lock:
            self.ended = True
            for take in self.takes:
                take.blocks.put(None)

    def join(self, take: _Take) -> None:
        with self._lock:
            take.rate, take.source = self.rate, self
            wanted, blocks = 0 if take.since is None else min(self._total - take.since, self._length), []
            take.began = self._total - max(wanted, 0)
            for block in reversed(self._past):
                if wanted <= 0:
                    break
                blocks.append(block[-wanted:])
                wanted -= len(block)
            for block in reversed(blocks):
                take.blocks.put(block)
            self.takes.append(take)
            if self.ended:
                take.blocks.put(None)

    def leave(self, take: _Take) -> bool:
        """Whether nobody listens any more."""
        with self._lock:
            if take in self.takes:
                self.takes.remove(take)
            return not self.takes


class _Frames:
    """Cuts what comes from a microphone into frames of 32 ms at 16 kHz."""

    def __init__(self, take: _Take) -> None:
        import numpy as np
        self._take, self._rest, self._resampler = take, np.zeros(0, "float32"), None

    def feed(self, block: "np.ndarray") -> "list[np.ndarray]":
        import numpy as np
        sound = block.mean(axis=1, dtype="float32")             # all channels: a sound card may use only one of them
        if self._take.rate != RATE:
            self._resampler = self._resampler or _Resampler(self._take.rate)
            sound = self._resampler.feed(sound)
        sound = np.concatenate([self._rest, sound])
        whole = len(sound) // FRAME * FRAME
        self._rest = sound[whole:]
        return [sound[at:at + FRAME] for at in range(0, whole, FRAME)]


class _Audio:
    """Everything that talks to PortAudio, through sounddevice. All of it runs on `worker`, because PortAudio wants to be
    started, used and stopped from one thread, and only ever once at a time in the whole program."""

    def __init__(self) -> None:
        self.worker = _Worker("microphone", stay=True)
        self._sd: Any = None
        self._seen: object = None       # what was plugged in when PortAudio last looked
        self._sources: list[_Source] = []

    def names(self) -> list[str]:
        self._look_around()
        first = self._default()
        names = [device["name"] for device in self._inputs()]
        if first is not None:
            names.insert(0, first["name"])
        return list(dict.fromkeys(names))

    def _look_around(self) -> None:
        """PortAudio lists the devices once, when it starts. Start it again if something was plugged in since."""
        now = _plugged_in()
        if self._sd is None:
            self._sd = _import_sounddevice()
        elif now != self._seen and not self._sources:
            self._sd._terminate()
            self._sd._initialize()
        self._seen = now

    def _host(self) -> dict | None:
        """The part of Windows' sound system with full device names; the older parts cut them off or list them twice."""
        return next((host for host in self._sd.query_hostapis() if "WASAPI" in host["name"]), None)

    def _inputs(self) -> list[dict]:
        host = self._host()
        devices = [self._sd.query_devices(i) for i in host["devices"]] if host else list(self._sd.query_devices())
        return [d for d in devices if d["max_input_channels"] > 0 and not d["name"].endswith("[Loopback]")]

    def _default(self) -> dict | None:
        host = self._host()
        index = host["default_input_device"] if host else self._sd.default.device[0]
        return next((d for d in self._inputs() if d["index"] == index), None)

    def open(self, microphone: str, take: _Take) -> None:
        if take.over.is_set():
            return
        if open_one := next((source for source in self._sources if source.microphone == microphone and not source.ended), None):
            return open_one.join(take)
        self._look_around()
        device = self._default() or next(iter(self._inputs()), None)
        if microphone:
            device = next((d for d in self._inputs() if d["name"] == microphone), None)
            if device is None:
                raise EarsError(f"I can't find the microphone “{microphone}”. Plug it in, or choose another one in Settings.")
        if device is None:
            raise EarsError(BLOCKED if _blocked_by_windows() else NO_MICROPHONE)

        problem = None
        for way in self._ways(device, chosen=bool(microphone)):
            if take.over.is_set():
                return
            stream, source = None, _Source(microphone)
            source.join(take)
            try:
                stream = source.stream = self._sd.InputStream(dtype="float32", latency=0.1, callback=source.heard,
                                                              finished_callback=source.finished, **way)
                take.rate = source.rate = round(stream.samplerate)
                stream.start()
            except Exception as refusal:
                log.info("microphone refused %s: %s", {k: v for k, v in way.items() if k != "extra_settings"}, refusal)
                problem, take.source = problem or refusal, None
                source.leave(take)
                if stream is not None:
                    stream.close()
                    while not take.blocks.empty():
                        take.blocks.get_nowait()
                continue
            self._sources.append(source)
            return
        raise EarsError(self._explain(problem)) from problem

    def _ways(self, device: dict, chosen: bool) -> list[dict]:
        """Ways to ask, best first: as we need it, converted by Windows; as the device likes it; the old-fashioned way."""
        native = round(device["default_samplerate"]) or 48000
        channels = device["max_input_channels"]
        ways = [{"device": device["index"], "samplerate": native, "channels": 1},
                {"device": device["index"], "samplerate": native, "channels": channels}]
        if self._host():
            ways.insert(0, {"device": device["index"], "samplerate": RATE, "channels": 1,
                            "extra_settings": self._sd.WasapiSettings(auto_convert=True)})
            if not chosen:
                ways.append({"device": None, "samplerate": RATE, "channels": 1})
        else:
            ways.insert(0, {"device": device["index"], "samplerate": RATE, "channels": 1})
        return ways

    def _explain(self, problem: Exception | None) -> str:
        code = 0
        if problem is not None and len(problem.args) > 2 and isinstance(problem.args[2], tuple):
            code = problem.args[2][1] & 0xFFFFFFFF      # Windows' own error, passed on by PortAudio
        if code == 0x80070005 or _blocked_by_windows():
            return BLOCKED
        return {0x8889000A: BUSY, 0x88890010: NO_SOUND_SERVICE}.get(
            code, "The microphone won't start. Unplug it and plug it back in, or choose another one in Settings.")

    def close(self, take: _Take) -> None:
        source, take.source = take.source, None
        if source is not None and source.leave(take):
            self._sources.remove(source)
            source.stream.abort()
            source.stream.close()


_AUDIO = _Audio()


def _import_sounddevice() -> Any:
    """sounddevice would rather use any portaudio.dll it finds on PATH than the one that came with it."""
    import ctypes.util
    original = ctypes.util.find_library
    if sys.platform == "win32":
        ctypes.util.find_library = lambda name: None
    try:
        return importlib.import_module("sounddevice")
    except Exception as problem:
        raise EarsError(f"Voice is off, because the part that listens to the microphone won't load ({problem}).") from problem
    finally:
        ctypes.util.find_library = original


def _plugged_in() -> object:
    """Something that changes when a microphone comes, goes or becomes the default. Takes a millisecond, while restarting
    PortAudio can take half a second on a PC full of virtual sound cards, and people start talking right away."""
    if sys.platform != "win32":
        return object()
    winmm = ctypes.WinDLL("winmm")
    winmm.waveInMessage.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    names = []
    for device in range(winmm.waveInGetNumDevs()):      # the default one comes first
        size = ctypes.c_ulong()
        if winmm.waveInMessage(device, 0x812, ctypes.addressof(size), None):        # DRV_QUERYFUNCTIONINSTANCEIDSIZE
            return object()
        name = ctypes.create_unicode_buffer(size.value // 2 + 1)
        if winmm.waveInMessage(device, 0x811, ctypes.addressof(name), size.value):  # DRV_QUERYFUNCTIONINSTANCEID
            return object()
        names.append(name.value)
    return tuple(names)


def changes_show() -> bool:
    """Whether _plugged_in() can be compared over time on this computer."""
    return sys.platform == "win32"


def _blocked_by_windows() -> bool:
    """Whether the privacy settings keep desktop programs from the microphone. Only used to explain what went wrong."""
    if sys.platform != "win32":
        return False
    import winreg
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, path), (winreg.HKEY_CURRENT_USER, path),
                      (winreg.HKEY_CURRENT_USER, path + r"\NonPackaged")):
        try:
            with winreg.OpenKey(root, key) as opened:
                if winreg.QueryValueEx(opened, "Value")[0] == "Deny":
                    return True
        except OSError:
            pass
    return False


class _Resampler:
    """Brings any sample rate to 16 kHz, block by block, without clicks where the blocks meet."""

    def __init__(self, rate: int) -> None:
        import numpy as np
        common = math.gcd(rate, RATE)
        self._up, self._down = RATE // common, rate // common
        cutoff = min(1.0, RATE / rate) * 0.92
        half = math.ceil(12 / cutoff)
        self._taps = 2 * half
        distance = np.arange(1 - half, half + 1)[None, :] - np.arange(self._up)[:, None] / self._up
        kernels = np.sinc(cutoff * distance) * np.cos(np.pi * distance / (2 * half + 2)) ** 2
        self._kernels = (kernels / kernels.sum(axis=1, keepdims=True)).astype("float32")
        self._left = np.zeros(half - 1, "float32")
        self._phase = 0

    def feed(self, block: "np.ndarray") -> "np.ndarray":
        import numpy as np
        sound = np.concatenate([self._left, block])
        room = (len(sound) - self._taps + 1) * self._up - 1 - self._phase
        count = room // self._down + 1 if room >= 0 else 0
        places = self._phase + np.arange(count) * self._down
        self._phase += count * self._down
        self._left = sound[self._phase // self._up:]
        self._phase %= self._up
        if not count:
            return np.zeros(0, "float32")
        windows = np.lib.stride_tricks.sliding_window_view(sound, self._taps)[places // self._up]
        return np.einsum("ij,ij->i", windows, self._kernels[places % self._up]).astype("float32")


# --- judging what it hears ---

class _Meter:
    """Turns sound into a number from 0 to 1 that looks right: 0 in a quiet room, however noisy that room's quiet is, and
    lively for a normal voice, however timid the microphone."""

    def __init__(self) -> None:
        self.loudness = QUIET                               # of the last frame, in decibels
        self.room = QUIET                                   # the quietest it got in the last three seconds
        self._recent: deque[float] = deque(maxlen=94)
        self._voice = -28.0                                 # about how loud this voice gets
        self._level = 0.0

    def feed(self, frame: "np.ndarray") -> float:
        import numpy as np
        power = float(np.var(frame))                        # variance, because some microphones are off centre
        self.loudness = max(10 * math.log10(power), QUIET) if power > 0 else QUIET
        if power > 0 or self._recent:                       # exact silence at the start is a device waking up
            self._recent.append(self.loudness)
        self.room = max(min(self._recent, default=QUIET), -65)
        above = self.loudness - self.room - 9
        self._voice = max(self._voice - 0.1, self.loudness, self.room + 29)
        target = min(max(above / (self._voice - self.room - 9), 0.0), 1.0)
        self._level = max(target, self._level * 0.8 - 0.01)
        return self._level


class _Judge:
    """Decides when someone starts and stops talking, from one answer of the speech detector every 32 ms."""

    def __init__(self) -> None:
        self._speech = 0                    # frames of it so far
        self._loudest = QUIET
        self.count = 0
        self.first = self.last = 0
        self.talking = False

    def feed(self, likely: float, loudness: float) -> None:
        # Once someone talks, voices much softer than theirs are the TV or the voice chat, not them.
        if likely >= (0.35 if self._speech else 0.5) and loudness > self._loudest - 22:
            if not self._speech:
                self.first = self.count
            self._speech += 1
            self._loudest = max(self._loudest, loudness)
            self.last = self.count
            self.talking |= self._speech >= 5
        elif self._speech and not self.talking and self.count - self.last > 15:
            self._speech, self._loudest = 0, QUIET          # half a second later it was only a cough
        self.count += 1

    def enough(self, silence: float) -> bool:
        """Whether they talked, and have been quiet for so many seconds since."""
        return self.talking and (self.count - 1 - self.last) * FRAME >= silence * RATE

    @property
    def hopeless(self) -> bool:
        return not self._speech and self.count * FRAME / RATE >= PATIENCE


class _Silero:
    """The Silero speech detector, fed one frame at a time. Calling the loaded thing gives one for a new recording."""

    def __init__(self, load: Callable[[str], Any]) -> None:
        load("onnxruntime").disable_telemetry_events()      # nothing leaves this PC, not even that
        self._run = load("faster_whisper.vad").get_vad_model().session.run
        self.speech(self._blank(), 0, 0)                    # better to find out now that something is wrong

    def __call__(self) -> "_Silero":
        fresh = object.__new__(_Silero)
        fresh._run = self._run
        fresh._blank()
        return fresh

    def _blank(self) -> "np.ndarray":
        import numpy as np
        self._memory = np.zeros((1, 1, 128), "float32"), np.zeros((1, 1, 128), "float32")
        self._before = np.zeros(64, "float32")
        return np.zeros(FRAME, "float32")

    def speech(self, frame: "np.ndarray", loudness: float, room: float) -> float:
        import numpy as np
        sound = np.concatenate([self._before, frame])[None]
        answer, *self._memory = self._run(None, {"input": sound, "h": self._memory[0], "c": self._memory[1]})
        self._before = frame[-64:]
        return float(np.squeeze(answer))


class _Loudness:
    """The understudy: takes anything well above the noise of the room for speech."""

    def speech(self, frame: "np.ndarray", loudness: float, room: float) -> float:
        return 1.0 if loudness > room + 14 else 0.0


# --- getting the model ---

_DOWNLOADS = _Worker("download")        # one for everybody: two at once would write to the same file
SPEECH_FILES = r"(preprocessor_)?config\.json|model\.bin|tokenizer\.json|vocabulary\.\w+"


def fetch(repository: str, megabytes: int, folder: Path, files: str, what: str, on_progress: Callable[[float], None],
          cancel: threading.Event, revision: str = "main") -> None:
    """Get the files whose names fit from a repository on Hugging Face. Blocks until they're there or cancelled; next time it
    carries on where it stopped. Raises EarsError."""
    unwanted = threading.Event()
    job = _DOWNLOADS.do(lambda: _Download(repository, megabytes, folder, files, what, on_progress, unwanted, revision).run())
    if _wait(job, cancel):
        job.result()
    unwanted.set()


class _Download:
    """One try at fetching a model from Hugging Face. Every file ends up either complete and checked, or as a .part that the
    next try carries on with. Plain HTTPS: their own library brings a dozen packages and can't be stopped halfway."""

    def __init__(self, repository: str, megabytes: int, folder: Path, files: str, what: str, on_progress: Callable[[float], None],
                 unwanted: threading.Event, revision: str = "main") -> None:
        self._site = os.environ.get("HF_ENDPOINT", "").rstrip("/") or "https://huggingface.co"
        self._repository, self._megabytes, self._revision = repository, megabytes, revision
        self._names, self._what = files, what
        self._folder, self._report, self._unwanted = folder, on_progress, unwanted
        self._done = self._total = 0
        self._shown = -1.0

    def run(self) -> None:
        if self._unwanted.is_set():
            return
        import httpx
        try:
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(15), verify=_certificates(),
                              headers={"Accept-Encoding": "identity"}) as web:
                files = self._list(web)
                self._total = sum(file["size"] for file in files)
                self._folder.mkdir(parents=True, exist_ok=True)
                self._make_sure_it_fits(files)
                for file in files:
                    if not self._fetch(web, file):
                        return
            self._show(1.0)
        except httpx.HTTPStatusError as problem:
            code = problem.response.status_code
            log.warning("%s download: error %s", self._what, code)
            raise EarsError(f"Hugging Face doesn't have this {self._what} any more. Choose another one in Settings." if code == 404
                            else f"Hugging Face is having a bad moment (error {code}). Try again in a few minutes; "
                                 "it carries on where it stopped.") from problem
        except httpx.HTTPError as problem:
            log.warning("%s download: %s", self._what, type(problem).__name__)
            raise EarsError(CUT_OFF if self._done else OFFLINE.format(self._what)) from problem
        except OSError as problem:
            log.warning("%s download: %s", self._what, problem)
            if problem.errno == errno.ENOSPC or getattr(problem, "winerror", 0) == 112:
                raise EarsError(self._too_big()) from problem
            raise EarsError(f"Windows won't let me save the {self._what} in {self._folder}. Move the Sky folder "
                            "somewhere you can write, like your desktop, and try again.") from problem

    def _list(self, web: Any) -> list[dict]:
        """Name, size and checksum of every file we need, the big one last."""
        reply = web.get(f"{self._site}/api/models/{self._repository}/revision/{self._revision}", params={"blobs": "true"})
        reply.raise_for_status()
        try:
            facts = reply.json()
            files = [{"name": f["rfilename"], "size": int((f.get("lfs") or f)["size"]),
                      "sha256": (f.get("lfs") or {}).get("sha256"), "sha1": f.get("blobId"),
                      "url": f"{self._site}/{self._repository}/resolve/{facts['sha']}/{f['rfilename']}"}
                     for f in facts["siblings"]
                     if re.fullmatch(self._names, f["rfilename"])]
        except (ValueError, KeyError, TypeError, AttributeError) as problem:
            raise EarsError("Something other than Hugging Face answered. If this Wi-Fi has a sign-in page, open it in your "
                            "browser first, then try again.") from problem
        return sorted(files, key=lambda file: file["size"])

    def _make_sure_it_fits(self, files: list[dict]) -> None:
        have = sum(path.stat().st_size for path in self._folder.iterdir() if path.is_file())
        if shutil.disk_usage(self._folder).free < self._total - have + 50_000_000:
            raise EarsError(self._too_big())

    def _too_big(self) -> str:
        return f"This drive is full. The {self._what} needs about {self._megabytes} MB."

    def _fetch(self, web: Any, file: dict) -> bool:
        """Whether the file is there now. False when nobody wants it any more."""
        import httpx
        path = self._folder / file["name"]
        size = file["size"]
        if path.is_file() and path.stat().st_size == size:
            self._done += size
            return True
        part = path.with_name(path.name + ".part")
        start = self._done
        digest, have = self._checksum(file), 0
        if part.is_file() and part.stat().st_size <= size:
            with part.open("rb") as saved:
                while chunk := saved.read(1 << 20):
                    digest.update(chunk)
                    have += len(chunk)
                    if self._unwanted.is_set():
                        return False
        failures = 0
        while have < size:
            try:
                with web.stream("GET", file["url"], headers={"Range": f"bytes={have}-"} if have else {}) as reply:
                    if reply.status_code >= 500 or reply.status_code == 429:
                        raise httpx.HTTPStatusError("busy", request=reply.request, response=reply)
                    if have and reply.status_code != 206:       # it won't continue, so start over
                        digest, have = self._checksum(file), 0
                        if reply.status_code != 200:
                            continue
                    reply.raise_for_status()
                    with part.open("ab" if have else "wb") as saved:
                        for chunk in reply.iter_raw(1 << 17):
                            saved.write(chunk)
                            digest.update(chunk)
                            have += len(chunk)
                            failures = 0
                            self._done = start + have
                            self._show(self._done / self._total)
                            if self._unwanted.is_set():
                                return False
            except (httpx.TransportError, httpx.HTTPStatusError) as problem:
                status = getattr(getattr(problem, "response", None), "status_code", 500)
                failures += 1
                if failures > 4 or status < 500 and status != 429:
                    raise
                if self._unwanted.wait(0.5 * 2 ** failures):
                    return False
        if digest.hexdigest() != (file["sha256"] or file["sha1"]):
            part.unlink(missing_ok=True)
            raise EarsError(f"The {self._what} got damaged on the way. Try again.")
        part.replace(path)
        self._done = start + size
        return True

    @staticmethod
    def _checksum(file: dict) -> Any:
        # Big files have a SHA-256. Small ones only have the one git gives them, which counts the size as well.
        return hashlib.sha256() if file["sha256"] else hashlib.sha1(b"blob %d\0" % file["size"])

    def _show(self, progress: float) -> None:
        if progress - self._shown >= 0.002 or progress == 1.0 != self._shown:
            self._shown = progress
            self._report(min(progress, 1.0))


def _certificates() -> Any:
    """Trust what Windows trusts as well as the usual list: antivirus programs that look into HTTPS add themselves there."""
    import certifi
    import ssl
    context = ssl.create_default_context()
    usual = Path(certifi.where()).read_text("utf-8")        # as text, because OpenSSL may trip over the folder's name
    context.load_verify_locations(cadata="\n".join(line for line in usual.splitlines() if line.isascii()))
    return context
