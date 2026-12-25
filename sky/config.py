"""Settings, kept in one readable file next to the program. Delete the folder and Sky is gone."""
from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass, fields
from logging.handlers import RotatingFileHandler
from pathlib import Path

HOME = Path(os.environ.get("SKY_HOME") or Path(__file__).resolve().parent.parent / "data")
CHOICES = {
    "brain": ("claude", "key", "local"),
    "brain_service": ("openai", "google", "openrouter", "xai", "mistral", "groq", "other"),
    "claude_model": ("haiku", "sonnet", "opus"),
    "ask_before": ("worst", "risky", "everything"),
    "talk_back": ("never", "when_spoken_to", "always"),
    "screenshots": ("auto", "always", "never"),
    "say_yes": ("never", "messages", "most"),
    "rest_as": ("cloud", "waves", "nothing"),
    "bar_as": ("ball", "waves"),
    "tray_as": ("ball", "waves"),
    "listen_on": ("no", "while", "always"),
    "go_on": ("never", "games", "always"),
    "language": ("en", "de", "es", "fr", "it", "pt", "nl"),
}


@dataclass
class Settings:
    brain: str = "local"            # "claude" = the user's own Claude Code, "key" = a service on the internet, "local" = a model server
    brain_service: str = "openai"   # which one, for "key"; see brain/services.py
    claude_model: str = "sonnet"
    claude_path: str = ""           # empty = find claude.exe
    brain_url: str = ""             # e.g. http://127.0.0.1:18881/v1; empty = find one
    service_url: str = ""           # the address for an API key that isn't for one of the services we know
    brain_model: str = ""           # empty = pick the best one there
    brain_key: str = ""             # the keys of all services, see key; stored encrypted for this Windows user
    ask_before: str = "worst"       # the worst is money, what is gone for good, and what nobody asked for
    screenshots: str = "auto"       # "auto" sends a picture only when the list of controls isn't enough
    picture_side: int = 1280        # longest side of the picture the model gets
    max_steps: int = 40
    hotkey: str = "ctrl+alt+b"
    updates: bool = False           # ask GitHub once a day whether there is a new version
    updates_offered: bool = False
    updates_looked: int = 0         # when that was, in seconds since 1970
    seen_version: str = ""          # which one ran last, to say hello after an update
    dictate_key: str = ""           # starts and ends dictation; empty = none
    ears: bool = False              # voice input; turned on when the user agrees to the download
    ears_model: str = "small.en"
    language: str = "en"            # which one they speak, see voice/tongues.py; all but English need the other speech model
    wake: bool = False              # comes when it hears its name; the microphone stays on for that
    wake_offered: bool = False
    listen_on: str = "while"        # words count without its name: "while" it works for somebody and a moment longer, or always
    say_yes: str = "messages"       # what a yes out loud is enough for; "most" is everything but paying
    go_on: str = "games"            # click and type although the user is at the mouse or the keyboard as well: never, while they play, always
    memory: bool = True             # keep what the user says about themselves, in memory.txt
    microphone: str = ""            # empty = Windows default
    talk_back: str = "when_spoken_to"
    skip_small: bool = True         # says nothing about what anybody can see or hear, like music that goes on
    voice_offered: bool = False
    voice: str = ""                 # empty = pick one
    voice_speed: int = 100          # in percent
    orb_x: float = 0.5              # where the ball sits along the top edge, 0 to 1
    orb_screen: str = ""            # which monitor; empty = the main one
    hide_after: int = 10            # seconds without use until it puts itself away; 0 = never
    hue: int = 205                  # the colour, as an angle: 25 red, 105 yellow, 150 green, 205 sky blue, 330 pink
    vivid: int = 100                # and how much of it, in percent
    rest_as: str = "cloud"          # what is at the top of the screen while nobody needs it
    bar_as: str = "ball"            # and what moves in the bar and next to the clock: its face, or a wave
    tray_as: str = "ball"
    dress_up: bool = True           # a hat on holidays, see face/hats.py
    attached: bool = True           # the bar is part of the screen's edge, or floats below it
    see_bar: int = 0                # how see-through each part is, in percent
    see_rest: int = 0
    see_ball: int = 0
    see_settings: int = 0           # menus, too
    see_marker: int = 0
    hide_in_games: bool = True      # disappear while something runs full screen
    hide_from_capture: bool = True  # keep the orb out of screenshots, its own included

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        """Read the file. Unknown, missing or broken values fall back to the defaults, never to an error."""
        try:
            raw = json.loads((path or HOME / "settings.json").read_text("utf-8"))
        except (OSError, ValueError):
            raw = {}
        raw, good = raw if isinstance(raw, dict) else {}, {}
        for f in fields(cls):
            value = raw.get(f.name, f.default)
            if type(f.default) is float and type(value) is int:
                value = float(value)
            if type(value) is not type(f.default) or value not in CHOICES.get(f.name, (value,)):
                value = f.default
            good[f.name] = value
        good["brain_key"] = _unprotect(good["brain_key"])
        good["orb_x"] = min(max(good["orb_x"], 0.0), 1.0)
        good["max_steps"] = min(max(good["max_steps"], 1), 200)
        good["picture_side"] = min(max(good["picture_side"], 640), 2560)
        good["voice_speed"] = min(max(good["voice_speed"], 70), 170)
        good["hue"], good["vivid"], good["hide_after"] = good["hue"] % 360, min(max(good["vivid"], 0), 100), max(good["hide_after"], 0)
        for part in good:
            if part.startswith("see_"):
                good[part] = min(max(good[part], 0), 100)
        return cls(**good)

    @property
    def address(self) -> str:
        """The server that somebody has typed in for the brain that is picked, or ""."""
        return self.service_url.strip() if self.brain == "key" and self.brain_service == "other" else self.brain_url.strip() if self.brain == "local" else ""

    @property
    def key(self) -> str:
        """The key for the brain that is picked, and never one that belongs to somebody else."""
        return self._keys().get(self._lock_name, "")

    def with_key(self, key: str) -> str:
        """What brain_key becomes when this is the key for the brain that is picked."""
        keys = {name: each for name, each in (self._keys() | {self._lock_name: key.strip()}).items() if each}
        return json.dumps(keys) if keys else ""

    @property
    def _lock_name(self) -> str:
        """Every key belongs to one service, or to the one server it was typed in for."""
        return self.brain_service if self.brain == "key" and self.brain_service != "other" else _server(self.address)

    def _keys(self) -> dict[str, str]:
        try:
            found = json.loads(self.brain_key)
        except ValueError:
            found = None
        if isinstance(found, dict):
            return {str(name): str(key) for name, key in found.items()}
        return {_server(self.brain_url): self.brain_key} if self.brain_key else {}      # from before 1.0, when there was only one

    def save(self, path: Path | None = None) -> None:
        from . import store
        store.write(path or HOME / "settings.json", json.dumps(asdict(self) | {"brain_key": _protect(self.brain_key)}, indent=2))


def _server(address: str) -> str:
    """ "at 127.0.0.1:1234": the same however the rest of the address is written."""
    host = re.sub(r"^\w+://", "", address.strip().lower()).split("/")[0].rpartition("@")[2]
    return "at " + re.sub(r"^localhost\b", "127.0.0.1", host)


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(function: str, data: bytes) -> bytes:
    """Windows' own per-user encryption."""
    crypt32, kernel32 = ctypes.WinDLL("crypt32"), ctypes.WinDLL("kernel32")
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    source = ctypes.create_string_buffer(data, len(data))
    given, got = _Blob(len(data), ctypes.addressof(source)), _Blob()
    if not getattr(crypt32, function)(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(got)):
        raise OSError(f"{function} failed")
    try:
        return ctypes.string_at(got.data, got.size)
    finally:
        kernel32.LocalFree(got.data)


def _protect(key: str) -> str:
    if not key or sys.platform != "win32":
        return ""       # never write a key in the clear
    return base64.b64encode(_dpapi("CryptProtectData", key.encode())).decode()


def _unprotect(stored: str) -> str:
    if not stored or sys.platform != "win32":
        return ""
    try:
        return _dpapi("CryptUnprotectData", base64.b64decode(stored)).decode()
    except (OSError, ValueError):
        return ""       # copied from another computer or user


def set_up_log(debug: bool = False) -> None:
    """data/log.txt: what it did and how long it took. Never what was typed, unless --debug asks for it."""
    HOME.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(HOME / "log.txt", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname).1s %(name)s: %(message)s"))
    root = logging.getLogger("sky")
    root.addHandler(handler)
    root.setLevel(logging.DEBUG if debug else logging.INFO)
