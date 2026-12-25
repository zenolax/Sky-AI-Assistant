"""Helps the user get Claude Code: runs Windows' own installer, and opens Claude Code itself for the sign-in.

Sky offers no Claude login of its own and stays out of the sign-in. That happens in Claude Code's window and on
Anthropic's page in the browser. All we ever ask Claude Code is whether someone is signed in; nothing is kept or logged.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BY_HAND = "code.claude.com/docs/en/setup"
NOT_INSTALLED = "Claude Code isn't on this PC yet. Install it first."

ALREADY_THERE = {0x8A15002B, 0x8A150061, 0x8A15010D}
CALLED_OFF = {0x8A150005, 0x8A15010C, 0x800704C7}
# winget's exit codes: https://github.com/microsoft/winget-cli/blob/master/doc/windows/package-manager/winget/returnCodes.md
WHY = {
    "I can't reach the internet, or it dropped out halfway. Check your connection and try again.":
        {0x8A150008, 0x8A15002E, 0x8A150040, 0x8A150045, 0x8A15006B, 0x8A15006D, 0x8A150086, 0x8A150107},
    "The rules on this PC don't allow installing programs this way. Ask whoever looks after it.": {0x8A15003A, 0x8A15010F},
    "Another program is being installed right now. Let it finish and try again.": {0x8A150101, 0x8A150102, 0x8A150103, 0x80070652},
    "This drive is full. Make some room and try again.": {0x8A150105, 0x80070070},
    "Restart the PC to finish installing Claude Code.": {0x8A150109, 0x8A15010B},
    "Restart the PC and try again.": {0x8A15010A},
    f"Windows' installer can't find Claude Code. You can install it yourself from {BY_HAND}":
        {0x8A15000B, 0x8A150012, 0x8A150014, 0x8A150015},
    "What came down wasn't what Anthropic published, so nothing was installed. Try again later.": {0x8A150011, 0x8A15003F},
}


class SetupError(Exception):
    """It didn't work. The message is a plain sentence for the user."""


def install(on_line: Callable[[str], None], cancel: threading.Event) -> None:
    """Install Claude Code with winget. Returns when it's there, or when cancelled. Raises SetupError when it can't be done.

    This accepts Anthropic's and Microsoft's terms for the user, so only call it when they pressed a button that says so."""
    # The alias in WindowsApps can be looked up on PATH, but PATH isn't always in order.
    winget = shutil.which("winget") or shutil.which("winget", path=os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps"))
    if not winget:
        raise SetupError("This PC has no winget, the installer that comes with Windows. Get “App Installer” from the Microsoft "
                         f"Store and try again, or install Claude Code yourself from {BY_HAND}")
    on_line("Asking Windows to install Claude Code")
    said = ""

    def tell(text: str) -> None:
        """winget speaks the language of the PC, with a progress bar in between. The amounts are the same everywhere."""
        nonlocal said
        amounts = re.findall(r"([\d.,]+ ?[KMG]B) */ *([\d.,]+ ?[KMG]B)", text)
        if amounts:
            now, total = amounts[-1]
            line = "Installing Claude Code" if now == total else f"Downloading Claude Code, {now} of {total}"
            if line != said:
                said = line
                on_line(line)

    code = _run([winget, "install", "--id", "Anthropic.ClaudeCode", "-e", "--source", "winget", "--silent",
                 "--accept-package-agreements", "--accept-source-agreements"], tell, cancel, seconds=1800)
    if code is None or code in CALLED_OFF:
        if not cancel.is_set():
            raise SetupError("The installation was stopped before it was done.")
        return
    log.info("winget finished with %#x", code)
    if code == 0:
        on_line("Claude Code is installed")
    elif code in ALREADY_THERE:
        on_line("Claude Code was already installed")
    else:
        if code >> 16 == 0x8007 and 12001 <= code & 0xFFFF <= 12190:        # Windows' own words for "no internet"
            code = 0x8A150107
        raise SetupError(next((why for why, codes in WHY.items() if code in codes),
                              f"Windows' installer gave up (error {code:#x}). You can install Claude Code yourself from {BY_HAND}"))


def open_claude_code(claude_path: str, cancel: threading.Event) -> bool:
    """Open Claude Code in its own window, where the person signs in with Anthropic, and wait until that window is gone.
    Whether someone is signed in now. Sky is no part of the sign-in and sees nothing of it."""
    if not claude_path or not Path(claude_path).is_file():
        raise SetupError(NOT_INSTALLED)
    try:
        process = subprocess.Popen([str(claude_path), "auth", "login"], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    except OSError as problem:
        raise SetupError(f"Windows won't start Claude Code ({problem.strerror or problem}).") from problem
    while process.poll() is None and not cancel.wait(.3):
        pass
    if cancel.is_set():
        _end(process)
        return False
    return signed_in(claude_path)


def signed_in(claude_path: str) -> bool:
    """Whether Claude Code says someone is signed in. It says more than that; the rest is thrown away unread."""
    try:
        answer = subprocess.run([str(claude_path), "auth", "status", "--json"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=30, creationflags=NO_WINDOW).stdout
        return json.loads(answer).get("loggedIn") is True
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return False


def _run(command: list[str], on_text: Callable[[str], None], cancel: threading.Event, seconds: float) -> int | None:
    """Run a program without a window and hand over what it prints as it comes. Returns its exit code, or None when it was
    cancelled or took too long."""
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
    except OSError as problem:
        raise SetupError(f"Windows won't start {Path(command[0]).stem} ({problem.strerror or problem}).") from problem
    printed: queue.SimpleQueue[bytes] = queue.SimpleQueue()

    def read() -> None:
        while chunk := process.stdout.read1(65536):
            printed.put(chunk)
    threading.Thread(target=read, name="setup output", daemon=True).start()

    until = time.monotonic() + seconds
    try:
        while True:
            # Look first whether it's done and then for its last words.
            code = process.poll()
            try:
                chunk = printed.get(timeout=0.3 if code is not None else 0.05)
            except queue.Empty:
                chunk = b""
            if cancel.is_set() or time.monotonic() > until:
                return None
            if code is not None and not chunk:
                return code & 0xFFFFFFFF
            on_text(chunk.decode("utf-8", "replace"))
    finally:
        _end(process)


def _end(process: subprocess.Popen) -> None:
    """Stop it, and Claude Code itself when that hides behind a script."""
    if process.poll() is None:
        for child in _children(process.pid) if sys.platform == "win32" else ():
            kernel32 = ctypes.WinDLL("kernel32")
            kernel32.OpenProcess.restype = ctypes.c_void_p
            handle = ctypes.c_void_p(kernel32.OpenProcess(1, False, child))
            if handle:
                kernel32.TerminateProcess(handle, 1)
                kernel32.CloseHandle(handle)
        process.kill()
    try:
        process.wait(5)
    except (OSError, subprocess.TimeoutExpired):
        pass


class _Entry(ctypes.Structure):         # PROCESSENTRY32W
    _fields_ = [("size", ctypes.c_uint32), ("usage", ctypes.c_uint32), ("id", ctypes.c_uint32), ("heap", ctypes.c_size_t),
                ("module", ctypes.c_uint32), ("threads", ctypes.c_uint32), ("parent", ctypes.c_uint32), ("priority", ctypes.c_int32),
                ("flags", ctypes.c_uint32), ("name", ctypes.c_wchar * 260)]


def _children(parent: int) -> list[int]:
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snapshot, entry, found = ctypes.c_void_p(kernel32.CreateToolhelp32Snapshot(2, 0)), _Entry(size=ctypes.sizeof(_Entry)), []
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        if entry.parent == parent and entry.name.lower() in ("claude.exe", "node.exe"):
            found.append(entry.id)
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return found
