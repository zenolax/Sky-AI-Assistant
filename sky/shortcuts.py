"""Icons on the desktop and in the Start menu, and starting together with Windows. All of it for this Windows user only.

Running from source there is no Sky.exe to point at, and then nothing here does anything.
"""
from __future__ import annotations

import ctypes
import logging
import re
import sys
import threading
from pathlib import Path

log = logging.getLogger(__name__)

NAME = "Sky"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
SWITCHED_OFF = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"     # by the user, in Task Manager
DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"
START_MENU = "{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}"


def program() -> Path | None:
    """Sky.exe, or None when running from source."""
    if sys.platform != "win32":
        return None
    path = Path(__file__).resolve().parents[2] / f"{NAME}.exe"
    return path if path.is_file() else None


def add(desktop: bool, start_menu: bool) -> bool:
    """Put an icon on the desktop, in the Start menu, or both. Whether that happened; it can take a second.
    Raises OSError when Windows won't have it."""
    exe = program()
    if exe is None:
        return False
    for wanted, place in ((desktop, DESKTOP), (start_menu, START_MENU)):
        if wanted:
            folder = _folder(place)
            folder.mkdir(parents=True, exist_ok=True)
            _on_a_thread_with_com(lambda: _write(folder / f"{NAME}.lnk", exe))
    return True


def remove() -> None:
    """Take both icons away again."""
    if sys.platform == "win32":
        for place in (DESKTOP, START_MENU):
            (_folder(place) / f"{NAME}.lnk").unlink(missing_ok=True)


def runs_at_login() -> bool:
    """Whether Windows starts this very copy when the user signs in."""
    exe = program()
    if exe is None:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            if winreg.QueryValueEx(key, NAME)[0].casefold() != f'"{exe}"'.casefold():
                return False                # another copy, or this one before its folder was moved
    except OSError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SWITCHED_OFF) as key:
            return not winreg.QueryValueEx(key, NAME)[0][0] & 1
    except (OSError, IndexError, TypeError):
        return True


def run_at_login(on: bool) -> None:
    exe = program()
    if exe is None:
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if on:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, f'"{exe}"')
        else:
            _forget(key)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SWITCHED_OFF, access=winreg.KEY_SET_VALUE) as key:
            _forget(key)                    # or Windows would go on skipping it
    except OSError:
        pass


def _forget(key, name: str = NAME) -> None:
    import winreg
    try:
        winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def _folder(known: str) -> Path:
    """Where Windows keeps something for this user. The desktop is often inside OneDrive, so guessing won't do."""
    class Guid(ctypes.Structure):
        _fields_ = [("bytes", ctypes.c_ubyte * 16)]
    guid, found = Guid(), ctypes.c_wchar_p()
    ole32, shell32 = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32")
    ole32.CLSIDFromString(ctypes.c_wchar_p(known), ctypes.byref(guid))
    result = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(found))
    path = found.value
    ole32.CoTaskMemFree(found)
    if result or not path:
        raise OSError("Windows doesn't say where that folder is")
    return Path(path)


def _write(link: Path, exe: Path) -> None:
    # Not through WScript.Shell: that loses every letter that isn't in the PC's own alphabet, and some PCs have it switched off.
    from comtypes import CLSCTX_INPROC_SERVER, CoCreateInstance
    from comtypes.persist import IPersistFile
    from comtypes.shelllink import IShellLinkW, ShellLink
    shortcut = CoCreateInstance(ShellLink._reg_clsid_, IShellLinkW, CLSCTX_INPROC_SERVER)
    shortcut.SetPath(str(exe))
    shortcut.SetWorkingDirectory(str(exe.parent))
    shortcut.SetIconLocation(str(exe), 0)
    shortcut.SetDescription("Does things on your PC when you ask")
    shortcut.QueryInterface(IPersistFile).Save(str(link), True)


def _on_a_thread_with_com(job) -> None:
    """comtypes ties COM to the thread that imports it, and that must never be Qt's."""
    problems = []

    def run() -> None:
        sys.coinit_flags = 0
        try:
            import comtypes
            comtypes.CoInitializeEx()
            try:
                job()
            finally:
                comtypes.CoUninitialize()
        except Exception as problem:
            log.warning("shortcut: %s", problem)
            problems.append(problem)
    thread = threading.Thread(target=run, name="shortcuts", daemon=True)
    thread.start()
    thread.join(10)
    if thread.is_alive() or problems:
        raise OSError("Windows wouldn't make the shortcut") from (problems[0] if problems else None)
