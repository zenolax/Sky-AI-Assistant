"""What Sky has answered lately, for whoever missed it.

The last hundred answers and what they were for, in data/replies.json, until the user clears them. They are for the user alone: the
settings show them, and the brain doesn't get them.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import NamedTuple

from . import config, store
from .memory import refusal

log = logging.getLogger("sky.replies")
MOST, LONGEST = 100, 8000       # answers, and characters in one
SECRET = "I didn't keep this one. It looked as if there was a password or a card number in it."
# "What's my wifi password?" makes whatever comes back a password, even if it doesn't say so.
_FOR_A_SECRET = re.compile(r"\b(?:what|which|show|tell|read|get|give|find|look up|copy|remind)\b.*\b(?:pass\s?(?:words?|codes?|phrase)(?! manager)|pin|cvv|cvc|(?:security|recovery|backup|2fa|login|verification) codes?|(?:api|secret|private) key)\b", re.I)
_lock = threading.Lock()


class Reply(NamedTuple):
    at: float                   # seconds since 1970
    asked: str
    said: str
    ok: bool = True             # it worked


def keep(asked: str, said: str, ok: bool = True, at: float | None = None) -> None:
    """Never raises: an answer is worth more than a note of it."""
    asked, said = " ".join(asked.split())[:400], said.strip()[:LONGEST]
    if not said:
        return
    if refusal(said) or refusal(asked) or _FOR_A_SECRET.search(asked) and len(said.split()) < 40:
        asked, said = "", SECRET
    try:
        with _lock:
            _write([*_read(), Reply(at or time.time(), asked, said, ok)][-MOST:])
    except OSError as error:
        log.info("couldn't write down the answer: %s", type(error).__name__)


def recent() -> list[Reply]:
    """The newest one first."""
    try:
        with _lock:
            return _read()[::-1]
    except OSError:
        return []


def clear() -> None:
    with _lock:
        _write([])


def _file() -> Path:
    return config.HOME / "replies.json"


def _read() -> list[Reply]:
    try:
        return [Reply(float(at), str(asked), str(said), bool(ok)) for at, asked, said, ok in json.loads(store.read(_file()))]
    except (ValueError, TypeError):
        return []               # there is none yet, or somebody has been writing in it


def _write(replies: list[Reply]) -> None:
    store.write(_file(), json.dumps(replies, ensure_ascii=False, indent=0))
