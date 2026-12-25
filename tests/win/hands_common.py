"""Shared by the Wine tests: starts the test window, reads what it wrote down, and plays the part of the user."""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time

sys.coinit_flags = 0
if extra := os.environ.get("SKY_WINE"):         # Wine's UI Automation needs a little help, and this is the folder with it
    sys.path.insert(0, extra)
    import wineshim  # noqa: F401

from sky.config import Settings
from sky.contracts import Rect
from sky.control import Control
from sky.hands import windows
from sky.hands.desktop import WindowsDesktop
from sky.hands.win32 import user32

HERE = os.path.dirname(os.path.abspath(__file__))


class TestWindow:
    __test__ = False

    def __init__(self, *place: int) -> None:
        folder = tempfile.mkdtemp()
        self.log, self.orders = os.path.join(folder, "log"), os.path.join(folder, "orders")
        for path in (self.log, self.orders):
            open(path, "w").close()
        self.process = subprocess.Popen([sys.executable, os.path.join(HERE, "hands_window.py"), self.log, self.orders,
                                         *map(str, place)])
        self.wait("ready", 40)
        self.handle = until(lambda: next((w.handle for w in windows.visible_windows() if w.title == "Hands test window"), 0))
        self.places = {name: Rect(*r) for name, r in self.state()["places"].items()}

    def events(self, what: str = "") -> list[dict]:
        lines = open(self.log, encoding="utf-8").read().splitlines()
        return [e for e in map(json.loads, lines) if not what or e["what"] == what]

    def wait(self, what: str, seconds: float = 4, after: int = 0) -> dict:
        found = until(lambda: self.events(what)[after:], seconds)
        assert found, f"no {what!r} within {seconds} s; saw {[e['what'] for e in self.events()][-8:]}"
        return found[-1]

    def tell(self, order: str, answer: str = "") -> dict | None:
        before = len(self.events(answer)) if answer else 0
        with open(self.orders, "a", encoding="utf-8") as f:
            f.write(order + "\n")
        return self.wait(answer, 8, before) if answer else None

    def state(self) -> dict:
        return self.tell("state", "state")

    def front(self) -> None:
        assert windows.focus(self.handle)

    def close(self) -> None:
        self.process.kill()


def until(check, seconds: float = 4):
    end = time.monotonic() + seconds
    while True:
        found = check()
        if found or time.monotonic() > end:
            return found
        time.sleep(0.03)


def desktop(control: Control | None = None, **settings) -> WindowsDesktop:
    windows.make_dpi_aware()
    made = WindowsDesktop(control or Control(), Settings(**settings))
    made._reader.limit = 25                 # Wine needs seconds for what Windows does in milliseconds
    return made


def user(*command: str) -> None:
    """The user's own hands: a real X11 event, which Wine passes on like one from a device.

    Wine starts Linux programs but gives back no handle to wait on, so the shell leaves a file when it's done.
    """
    done = f"/tmp/hands-{os.getpid()}-{time.monotonic_ns()}"
    line = ctypes.create_unicode_buffer(f'"Z:\\bin\\sh" -c "xdotool {" ".join(command)}; touch {done}"')
    startup, made = (ctypes.c_uint64 * 13)(104), (ctypes.c_uint64 * 3)()
    ctypes.WinDLL("kernel32").CreateProcessW(None, line, None, None, False, 0, None, None, startup, made)
    there = "Z:" + done.replace("/", "\\")
    assert until(lambda: os.path.exists(there), 10), "xdotool did not run"
    os.remove(there)


def nothing_held() -> bool:
    return not any(user32.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4, 0x10, 0x11, 0x12, 0x5B, 0x5C, 0x0D, 0x09, 0x41))
