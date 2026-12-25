"""Sky's own files, and nobody else's business.

They are written in one go, so there is never half of one. Another program may have one open for a moment, and then it must not look as if
it were empty. And a command that Sky runs for somebody could write in here, by mistake or because a page talked it into it. So everything
that decides what Sky does is looked at before and after, and put back.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from . import config
from .contracts import DesktopError

log = logging.getLogger("sky.store")
KEPT = ("settings.json", "memory.txt", "routines.txt", "reminders.json")
TRIES, PAUSE = 5, 0.04
_lock = threading.RLock()
_mine: dict[Path, bytes] = {}           # what we wrote ourselves since the last look


class Unwritable(DesktopError, OSError):
    """Windows doesn't let us at our own file."""


def read(path: Path) -> str:
    """What is in a file, "" when there is none."""
    for left in reversed(range(TRIES)):
        try:
            return path.read_text("utf-8-sig", "replace")
        except (FileNotFoundError, NotADirectoryError):
            return ""
        except OSError as error:
            if not left:
                raise Unwritable("Windows doesn't let me read one of my own files right now.") from error
            time.sleep(PAUSE)
    return ""


def write(path: Path, text: str) -> None:
    """Put this in a file, in place of what was there."""
    data = text.encode()
    with _lock:
        for left in reversed(range(TRIES)):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_suffix(".tmp")
                temp.write_bytes(data)
                temp.replace(path)
                break
            except OSError as error:
                if not left:
                    raise Unwritable("I can't write in my own folder right now. Is the disk full?") from error
                time.sleep(PAUSE)
        _mine[path] = data


def look() -> dict[Path, bytes]:
    """Everything that decides what Sky does, as it is now."""
    with _lock:
        _mine.clear()
        return {path: data for path in _all() if (data := _bytes(path)) is not None}


def put_back(before: dict[Path, bytes]) -> list[str]:
    """Undo what somebody else has changed since then. Returns the names of those files."""
    changed = []
    with _lock:
        for path in dict.fromkeys([*before, *_all()]):
            ought = _mine.get(path, before.get(path))
            if _bytes(path) == ought:
                continue
            changed.append(path.name)
            try:
                path.unlink(missing_ok=True) if ought is None else (path.parent.mkdir(parents=True, exist_ok=True), path.write_bytes(ought))
            except OSError as error:
                log.warning("couldn't put %s back: %s", path.name, type(error).__name__)
    if changed:
        log.warning("a command changed %s, and that has been undone", ", ".join(changed[:5]))
    return changed


def _all() -> list[Path]:
    return [*(config.HOME / name for name in KEPT), *Path(__file__).parent.rglob("*.py")]


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None
