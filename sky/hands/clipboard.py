"""The clipboard: putting a text on it, and borrowing it for a moment without anybody losing what they had there."""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from collections.abc import Callable

from ..contracts import DesktopError
from . import windows
from .win32 import gdi32, kernel32, user32

log = logging.getLogger("sky.hands")

TEXT, DRAWING = 13, 14
MOST = 64 << 20             # bytes. More than that isn't worth holding on to for a moment
LATE = 4.0                  # seconds in which a slow program may still come up with what it was asked for
# These aren't plain memory. Windows makes the first few again out of others, and the rest belong to one program alone.
_HANDLES = {2, 3, 9, *range(0x80, 0x8F), *range(0x200, 0x400)}


def _open() -> None:
    for _ in range(20):                     # another program may have it open for a moment
        if user32.OpenClipboard(None):
            return
        time.sleep(0.03)
    raise DesktopError("Another program is holding on to the clipboard.")


def _get(kind: int) -> bytes | None:
    handle = user32.GetClipboardData(kind)
    size = kernel32.GlobalSize(handle) if handle else 0
    at = kernel32.GlobalLock(handle) if size else None
    if not at:
        return None
    try:
        return ctypes.string_at(at, size)
    finally:
        kernel32.GlobalUnlock(handle)


def _put(kind: int, data: bytes) -> bool:
    memory = kernel32.GlobalAlloc(2, max(len(data), 1))
    ctypes.memmove(kernel32.GlobalLock(memory), data, len(data))
    kernel32.GlobalUnlock(memory)
    if user32.SetClipboardData(kind, memory):
        return True                         # it belongs to Windows now
    kernel32.GlobalFree(memory)
    return False


def set_text(text: str) -> None:
    _open()
    try:
        user32.EmptyClipboard()
        if not _put(TEXT, text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"):
            raise DesktopError("Windows wouldn't take that on the clipboard.")
    finally:
        user32.CloseClipboard()


def get_text() -> str:
    """What is on it, "" when that is no text."""
    _open()
    try:
        data = _get(TEXT) if user32.IsClipboardFormatAvailable(TEXT) else None
    finally:
        user32.CloseClipboard()
    return (data or b"").decode("utf-16-le", "ignore").split("\0")[0].replace("\r\n", "\n")


def _drawing() -> bytes | None:
    """An enhanced metafile, which is what some programs for charts and plans put there and nothing else."""
    handle = user32.GetClipboardData(DRAWING)
    size = gdi32.GetEnhMetaFileBits(handle, 0, None) if handle else 0
    data = ctypes.create_string_buffer(size) if 0 < size <= MOST else None
    return data.raw if data and gdi32.GetEnhMetaFileBits(handle, size, data) else None


def _save() -> list[tuple[int, bytes]] | None:
    """Everything on it, or None when it can't be put back: too much to carry around, or nothing of the kind one can keep."""
    kept, size, kind, lost = [], 0, 0, False
    _open()
    try:
        while kind := user32.EnumClipboardFormats(kind):
            data = _drawing() if kind == DRAWING else _get(kind) if kind not in _HANDLES else None
            lost = lost or data is None
            if data is not None:
                kept.append((kind, data))
                size += len(data)
            if size > MOST:
                return None
    finally:
        user32.CloseClipboard()
    return kept if kept or not lost else None


def _restore(kept: list[tuple[int, bytes]]) -> None:
    _open()
    try:
        user32.EmptyClipboard()
        for kind, data in kept:
            if kind != DRAWING:
                _put(kind, data)
            elif drawing := gdi32.SetEnhMetaFileBits(len(data), data):
                user32.SetClipboardData(DRAWING, drawing) or gdi32.DeleteEnhMetaFile(drawing)
        _put(user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing"), b"\0")    # it isn't news for the history
    finally:
        user32.CloseClipboard()


def borrow(copy: Callable[[], None], window: int = 0, patience: float = 0.7) -> str:
    """What copy() makes a window put on the clipboard. Afterwards the clipboard is as it was."""
    global _turn
    owner = user32.GetClipboardOwner()
    if owner and user32.IsHungAppWindow(owner):
        return ""                           # asking it for its things would hang us, too
    kept = _save()
    if kept is None:
        return ""
    _turn += 1
    before, end = user32.GetClipboardSequenceNumber(), time.monotonic() + patience
    copy()
    try:
        while user32.GetClipboardSequenceNumber() == before:
            if time.monotonic() > end:
                return ""                   # there was nothing to copy, or it takes its time
            time.sleep(0.02)
        try:
            time.sleep(0.03)                # some put one thing on it after the other
            return get_text()
        finally:
            _restore(kept)
    finally:
        threading.Thread(target=_watch, args=(_turn, windows.process_of(window)[0], user32.GetClipboardSequenceNumber(), time.monotonic(), kept), name="clipboard", daemon=True).start()


_turn = 0


def _watch(turn: int, program: int, seen: int, since: float, kept: list[tuple[int, bytes]]) -> None:
    """A slow program may still put it there when nobody waits for it any more. That has to go, unless somebody has done something since,
    because then it may be what they have copied themselves."""
    while turn == _turn and time.monotonic() < since + LATE:
        time.sleep(0.05)
        if (now := user32.GetClipboardSequenceNumber()) == seen:
            continue
        seen, owner = now, user32.GetClipboardOwner()
        if not program or not owner or windows.process_of(owner)[0] != program or windows.idle_for() < time.monotonic() - since - .1:
            return
        try:
            time.sleep(0.1)
            _restore(kept)
        except DesktopError as error:
            log.info("the clipboard stays as it is: %s", error)
        seen = user32.GetClipboardSequenceNumber()
