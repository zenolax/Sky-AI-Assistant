"""Text to speech. The voice is Phonon's (natural.py) if it's there, or else one of those that come with Windows.

One thread does all the talking, so callers never wait for it. Talking is a nicety: when there's no voice, no loudspeaker or no
Windows, it stays quiet instead of complaining.
"""
from __future__ import annotations

import ctypes
import logging
import math
import queue
import re
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, NamedTuple

from . import tongues
from .echo import Echo
from .natural import PEOPLE, SOMEBODY, Natural

log = logging.getLogger(__name__)

ASYNC, INTERRUPT, PLAIN_TEXT = 1, 2, 16         # SpeechVoiceSpeakFlags
PATIENCE = 8, .25                               # seconds that Windows gets to say something, and seconds more for each letter
ONECORE = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices"


class _Voice(NamedTuple):
    name: str
    token: Any
    gender: str
    language: str       # hexadecimal, 409 is US English


class Mouth:
    def __init__(self, voice: str = "", natural: Natural | None = None, speed: int = 100) -> None:
        self._wanted = voice                    # one of PEOPLE, one of voices(), or "" for the best there is
        self.speed = speed                      # in percent
        self.language = "en"                    # what it gets to read, unless that turns out to be English
        self.echo = Echo()                      # knows what it sounds like in this room, for whoever listens meanwhile
        self._held = False
        self.natural = natural or Natural()
        self.on_level: Callable[[float], None] = lambda level: None         # how loud it is right now, 0 to 1
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._latest = 0                        # counts what it was told, so it knows when something is no longer wanted
        self._speaking = False
        self._closed = False
        self._windows: _Windows | None = None

    def voices(self) -> list[str]:
        """The voices of Windows. Waits for them the first time, which can take a second: not for Qt's thread."""
        names, ready = [], threading.Event()

        def look() -> None:
            names.extend(self._windows_voices().names)
            ready.set()
        if self._start():
            self._jobs.put(look)
            ready.wait(8)
        return names

    def use(self, voice: str) -> None:
        """Talk with another voice from the next sentence on."""
        self._wanted = voice

    def get_ready(self) -> None:
        """There may be something to say soon. Loading the voice takes a moment, and this is a good one."""
        if self._person() and self._start():
            self._jobs.put(lambda: self.natural.load(self._person() or SOMEBODY))

    def rest(self) -> None:
        """Nobody has asked for anything in a while."""
        if self._thread is not None:
            self._jobs.put(self.natural.unload)

    def say(self, text: str, then: Callable[[], None] | None = None) -> None:
        """Say it, instead of whatever it was saying. Returns at once. `then` is called on another thread when it was heard to
        the end, or when there is no voice to say it with. If something interrupts it, it isn't."""
        text = speakable(text)
        if self._start() and text:
            self._speaking, self._held = True, False
            self._latest += 1
            self._jobs.put(lambda mine=self._latest: self._utter(text, mine, then))
        elif then:
            then()

    def hold(self, on: bool) -> None:
        """Wait in the middle of a sentence, because somebody seems to want something. Or go on with it."""
        self._held = on

    def hush(self) -> None:
        """Stop talking."""
        self._held = False
        if self._thread is not None and self._speaking:
            self._latest += 1
            self._jobs.put(lambda mine=self._latest: self._quiet(mine))

    @property
    def speaking(self) -> bool:
        """Whether it's talking right now. Whoever wants to listen should wait for this, or call hush."""
        return self._speaking

    def close(self) -> None:
        """Stop talking for good. Returns at once."""
        with self._lock:
            self._closed = True
            self._latest += 1
            if self._thread is not None:
                self._jobs.put(None)

    # --- on its own thread ---

    def _start(self) -> bool:
        with self._lock:
            if self._thread is None and not self._closed:
                self._thread = threading.Thread(target=self._run, name="mouth", daemon=True)
                self._thread.start()
            return not self._closed

    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            try:
                job()
            except Exception as problem:
                log.warning("the voice: %s", problem)
        self._speaking = False
        self.natural.unload()
        if self._windows:
            self._windows.close()
            self._windows = None

    def _quiet(self, mine: int) -> None:
        if mine == self._latest:
            self._speaking = False

    def _person(self) -> str:
        """Who to sound like, or "" when it's one of Windows' voices."""
        if not self.natural.possible or self._wanted and self._wanted not in PEOPLE or not self.natural.installed():
            return ""
        return self._wanted or SOMEBODY

    def _windows_voices(self) -> "_Windows":
        if self._windows is None:
            self._windows = _Windows()
        return self._windows

    def _utter(self, text: str, mine: int, then: Callable[[], None] | None) -> None:
        unwanted = lambda: mine != self._latest or _escape()
        if mine != self._latest:
            return
        english = tongues.is_english(text, self.language)
        said, person = None, self._person() if english else ""      # the people in natural.py only know English
        if person:
            try:
                said = self.natural.say(text, person, unwanted, self.on_level, self.speed / 100, lambda: self._held, self.echo)
            except Exception as problem:            # then the other one has to do
                log.warning("%s can't talk: %s", person, problem)
        if said is None:
            said = self._windows_voices().say(text, self._wanted, unwanted, self.speed / 100, "en" if english else self.language)
        self._quiet(mine)
        if said and then:
            then()


class _Windows:
    """The voices that come with Windows. COM ties them to the thread that made this."""

    def __init__(self) -> None:
        self.names: list[str] = []
        self._voices: list[_Voice] = []
        self._speaker = self._leave = None
        try:
            self._leave = _enter_com()
            self._speaker, self._voices = _connect()
            self.names = list(dict.fromkeys(voice.name for voice in self._voices))
            if not self._voices:
                log.info("no voice: Windows has none")
        except Exception as problem:
            log.info("no voice: %s", problem)

    def say(self, text: str, wanted: str, unwanted: Callable[[], bool], speed: float = 1.0, language: str = "en") -> bool:
        """Say it, and come back when it's over. Whether nobody interrupted it."""
        chosen = _choose(self._voices, wanted, language)
        if not self._voices or chosen is None and language != "en":
            chosen is None and language != "en" and log.info("Windows has no voice for %s", tongues.TONGUES[language].english)
            return not unwanted()
        try:
            if chosen is not None:
                self._speaker.Voice = chosen.token
        except Exception as problem:
            log.info("Windows won't use %s: %s", chosen.name, problem)
        try:
            self._speaker.Rate = round(10 * math.log(speed, 3))         # from -10 to 10, and 10 is three times as fast
            self._speaker.Speak(text, ASYNC | INTERRUPT | PLAIN_TEXT)
            until = time.monotonic() + PATIENCE[0] + PATIENCE[1] * len(text) / speed
            while not self._speaker.WaitUntilDone(0) and time.monotonic() < until:
                if unwanted():
                    self._speaker.Speak("", ASYNC | INTERRUPT | PLAIN_TEXT)
                    return False
                time.sleep(.03)
        except Exception as problem:            # no loudspeaker, for one; there may be one next time
            log.info("couldn't say it: %s", problem)
        return not unwanted()

    def close(self) -> None:
        self._speaker, self._voices = None, []
        if self._leave:
            self._leave()


def _escape() -> bool:
    """Esc stops it, whatever window is in front."""
    return sys.platform == "win32" and bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)


def _enter_com() -> Any:
    """Get COM going on this thread and return what undoes that. comtypes ties COM to whichever thread imports it first."""
    if sys.platform != "win32":
        raise OSError("not on Windows")
    sys.coinit_flags = 0
    import comtypes
    comtypes.CoInitializeEx()

    def leave() -> None:
        import gc
        gc.collect()                            # COM objects have to go before COM does
        comtypes.CoUninitialize()
    return leave


def _connect() -> tuple[Any, list[_Voice]]:
    """The speaker and its voices. Late bound, so comtypes needn't write any code to disk for it."""
    from comtypes.client import CreateObject
    speaker = CreateObject("SAPI.SpVoice", dynamic=True)
    voices: list[_Voice] = []
    try:
        voices += _describe(speaker.GetVoices())
    except Exception as problem:
        log.info("no classic voices: %s", problem)
    try:
        category = CreateObject("SAPI.SpObjectTokenCategory", dynamic=True)
        category.SetId(ONECORE, False)
        known = {voice.name for voice in voices}
        voices += [voice for voice in _describe(category.EnumerateTokens()) if voice.name not in known]
    except Exception as problem:
        log.info("no newer voices: %s", problem)
    return speaker, voices


def _describe(tokens: Any) -> list[_Voice]:
    found = []
    for i in range(tokens.Count):
        try:
            token = tokens.Item(i)
            facts = []
            for fact in ("Gender", "Language"):
                try:
                    facts.append(str(token.GetAttribute(fact)))
                except Exception:
                    facts.append("")
            # "Microsoft Zira Desktop" and "Microsoft Zira" are one and the same person
            name = re.sub(r" (Desktop|Mobile)\b", "", token.GetDescription(0)).strip()
            found.append(_Voice(name, token, *facts))
        except Exception as problem:
            log.info("skipped a voice: %s", problem)
    return found


def _choose(voices: list[_Voice], wanted: str, language: str = "en") -> _Voice | None:
    """The wanted voice if it's still there, else Zira, else another woman who speaks US English, else None: Windows' own choice.
    In another language it's the wanted one or the first, if they speak it."""
    if language != "en":
        able = [voice for voice in voices if any(int(code, 16) & 0x3ff == tongues.TONGUES[language].windows for code in re.findall(r"[0-9a-fA-F]+", voice.language))]
        return next((voice for voice in able if voice.name.casefold() == wanted.casefold()), able[0] if able else None)
    american = [v for v in voices if v.gender.lower() == "female" and "409" in v.language.split(";")]
    tests = [lambda v: wanted and v.name.casefold() == wanted.casefold(), lambda v: "zira" in v.name.lower(), lambda v: v in american]
    return next((voice for test in tests for voice in voices if test(voice)), None)


_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u23E9-\u23FA\u231A\u231B\uFE0E\uFE0F\u200D\u20E3\U000E0020-\U000E007F]+")


def speakable(text: str) -> str:
    """What a person would read out: no markdown, no addresses, no emoji."""
    text = re.sub(r"```.*?(```|\Z)", " ", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)\s]*(?:\s+\"[^\"]*\")?\)", r"\1", text)                          # [words](address)
    text = re.sub(r"<?\bhttps?://(?:www\.)?([^\s/?#>)\]]+)[^\s>)\]]*>?", lambda m: m[1].rstrip(".,;:!") + _tail(m[0]), text)
    text = re.sub(r"</?[a-zA-Z][^>\n]*>", " ", text)
    text = re.sub(r"^\s*([-*_]\s*){3,}$|^[\s|:-]+$", "", text, flags=re.M)                               # rules
    text = re.sub(r"^\s*(#{1,6}\s+|>\s?|[-*+•]\s+(\[[ xX]\]\s*)?)", "", text, flags=re.M)                 # headings, quotes, lists
    text = re.sub(r"\*\*|__|~~|`|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)", "", text)
    text = _EMOJI.sub(" ", text).replace("|", ", ")
    lines = [re.sub(r"\s+", " ", line).strip(" ,") for line in text.splitlines()]
    lines = [line if line[-1] in ".!?:;,…" else line + "." for line in lines if re.search(r"\w", line)]
    text = " ".join(lines)
    return re.sub(r"\s+([.,!?;:])", r"\1", text)


def _tail(address: str) -> str:
    """The punctuation that belongs to the sentence rather than to the address at its end."""
    return re.search(r"[.,;:!?]*$", address)[0]
