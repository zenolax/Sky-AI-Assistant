"""Listens for the summon hotkey, and while a task runs, notices when the user reaches for the mouse or keyboard.

It asks Windows for raw input only while a task runs, and never installs hooks: those sit in the middle of every
mouse move and make games stutter.
"""
from __future__ import annotations

import ctypes
import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable

from ..contracts import DesktopError
from . import windows
from .mouse_keys import find_key, parse_keys
from .win32 import HWND, MARK, MSG, RAWINPUT, RAWINPUTDEVICE, RAWINPUTHEADER, UINT, prepare_thread, user32

log = logging.getLogger("sky.watcher")

WM_CLOSE, WM_INPUT, WM_TIMER, WM_HOTKEY, WM_ERRAND = 0x0010, 0x00FF, 0x0113, 0x0312, 0x8000
MOUSE, KEYBOARD = 0, 1
BUTTON_DOWN = 0x0001 | 0x0004 | 0x0010 | 0x0040 | 0x0100
WHEEL = 0x0400 | 0x0800
ESCAPE = 0x1B
# Shift, Ctrl, Alt, Win and the lock keys mean nothing alone; volume and media keys are no reason to stop either.
IGNORED = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0x14, 0x90, 0x91, 0xFF, *range(0xA0, 0xA6), *range(0xAD, 0xB4)}
POLL = 0.033


class Movement:
    """Decides when the pointer is being moved by a person: about 40 pixels within 0.4 seconds, not our own doing."""
    DISTANCE, WINDOW, REPEAT = 40.0, 0.4, 0.2

    def __init__(self) -> None:
        self.reset(None, 0)

    def reset(self, spot: tuple[int, int] | None, moves: int) -> None:
        self._last, self._moves, self._landed = spot, moves, False
        self._path: deque[tuple[float, float]] = deque()
        self._told = -1e9

    def _add(self, now: float, distance: float) -> bool:
        while self._path and now - self._path[0][0] > self.WINDOW:
            self._path.popleft()
        if distance <= 1.5:                             # a mouse lying still can tremble by a pixel
            return False
        self._path.append((now, distance))
        if sum(d for _, d in self._path) <= self.DISTANCE or now - self._told < self.REPEAT:
            return False
        self._told = now
        return True

    def sample(self, now: float, spot: tuple[int, int] | None, put: tuple[int, int] | None, moves: int,
               ours: bool) -> bool:
        """The pointer is at `spot`; we last left it at `put`, after moving it `moves` times. True to report it."""
        if spot is None:
            return False
        if ours:                                        # we are moving it at this moment
            self._last = None
            return False
        if moves != self._moves:                        # we moved it since; what counts is how far it is from there
            self._last, self._moves, self._landed = put, moves, True
        self._last = self._last or spot
        distance = math.dist(self._last, spot)
        if self._landed and distance > 1.5:             # on a busy PC it can take a moment to show up there
            self._landed = False
            return False
        self._last, self._landed = spot, False
        return self._add(now, distance)

    def nudge(self, now: float, dx: int, dy: int) -> bool:
        """The user's mouse says it moved while we are moving the pointer. Mouse steps are finer than pixels."""
        return self._add(now, math.hypot(dx, dy) / 3)


class _Errand:
    def __init__(self, work: Callable[[], object]) -> None:
        self.work, self.result, self.done = work, None, threading.Event()


class Watcher:
    """on_summon() when the hotkey is pressed, on_summon("dictate") when it was another one with that name; on_user("escape" | "key" | "click" | "move") while guarding.

    Both are called on the watcher's own thread and have to be quick.
    """

    def __init__(self, on_summon: Callable[[], None], on_user: Callable[[str], None], desktop=None) -> None:
        self._on_summon, self._on_user = on_summon, on_user
        self._hands = getattr(desktop, "hands", None)
        self._thread: threading.Thread | None = None
        self._window = 0
        self._ready = threading.Event()
        self._errands: deque[_Errand] = deque()
        self._hotkeys: dict[str, tuple[int, int, int]] = {}         # by name, "" for the main one: (id, modifiers, key)
        self._last_id = 0
        self._marks_work = False                        # seen our own mark come back through raw input?
        self._guarding = False
        self._grace_until = self._polled_at = 0.0
        self._movement = Movement()
        self._held: set[int] = set()
        self._raw, self._raw_size = RAWINPUT(), UINT()

    # --- for everyone ---

    def start(self) -> None:
        if self._thread is None:
            self._ready.clear()
            self._thread = threading.Thread(target=self._run, name="sky-watcher", daemon=True)
            self._thread.start()
            self._ready.wait(5)

    def close(self) -> None:
        thread, self._thread = self._thread, None
        if thread is None:
            return
        if self._window:
            user32.PostMessageW(self._window, WM_CLOSE, 0, 0)
        if thread is not threading.current_thread():
            thread.join(2)

    def set_hotkey(self, combo: str, name: str = "") -> bool:
        """Use this combination to summon, or for something else that has a name. False when it makes no sense or another program has it: the old one stays.

        An empty combination turns the hotkey off.
        """
        self.start()
        return bool(self._call(lambda: self._take_hotkey(combo, name)))

    def guard(self, on: bool) -> None:
        """Watch for the user reaching for the mouse or keyboard, or stop watching."""
        self.start()
        self._call(lambda: self._set_guard(on))

    # --- on the watcher's thread ---

    def _call(self, work: Callable[[], object]) -> object:
        if threading.current_thread() is self._thread:
            return work()
        if not self._window:
            return None
        errand = _Errand(work)
        self._errands.append(errand)
        if not user32.PostMessageW(self._window, WM_ERRAND, 0, 0) or not errand.done.wait(2):
            log.warning("the watcher did not answer")
        return errand.result

    def _run(self) -> None:
        prepare_thread()
        # "STATIC" is a window class every Windows has, so there is no window procedure of ours to keep alive.
        # Everything we care about is posted, and the loop below sees it before the window does.
        self._window = user32.CreateWindowExW(0, "STATIC", "Sky", 0, 0, 0, 0, 0, HWND(-3), None, None, None) or 0
        if not self._window:
            log.error("no window to listen with: error %d", ctypes.get_last_error())
        self._ready.set()
        message = MSG()
        while self._window and user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.hwnd == self._window:
                if message.message == WM_CLOSE:
                    break
                try:
                    self._handle(message)
                except Exception:
                    log.exception("the watcher stumbled")
            user32.DispatchMessageW(ctypes.byref(message))
        self._set_guard(False)
        for name in list(self._hotkeys):
            self._take_hotkey("", name)
        if self._window:
            user32.DestroyWindow(self._window)
        self._window = 0

    def _handle(self, message: MSG) -> None:
        if message.message == WM_INPUT:
            if self._guarding:
                self._input(message.lParam)
        elif message.message == WM_TIMER:
            self._poll(time.monotonic())
        elif message.message == WM_HOTKEY:
            name = next((name for name, known in self._hotkeys.items() if known[0] == message.wParam), "")
            self._tell(self._on_summon, *([name] if name else []))
        elif message.message == WM_ERRAND:
            while self._errands:
                errand = self._errands.popleft()
                try:
                    errand.result = errand.work()
                finally:
                    errand.done.set()

    def _tell(self, callback: Callable, *what) -> None:
        try:
            callback(*what)
        except Exception:
            log.exception("a callback failed")

    def _take_hotkey(self, combo: str, name: str = "") -> bool:
        old = self._hotkeys.get(name)
        if not combo:
            if old:
                user32.UnregisterHotKey(self._window, old[0])
            self._hotkeys.pop(name, None)
            return True
        try:
            mods, main = parse_keys(combo)
            found = find_key(main, user32.GetKeyboardLayout(0), alone=False)
        except DesktopError as error:
            log.info("%s", error)
            return False
        if found is None or main in ("ctrl", "alt", "shift", "win", "altgr") or "altgr" in mods:
            return False
        spare = (main[0] == "f" and main[1:].isdigit()) or main in ("pause", "scrolllock")
        if not set(mods) - {"shift"} and not spare:
            return False                                # would take an ordinary key away from everything else
        flags = sum({"alt": 1, "ctrl": 2, "shift": 4, "win": 8}[m] for m in set(mods) | set(found[2]))
        if old and old[1:] == (flags, found[0]):
            return True
        self._last_id = number = self._last_id % 0xBFF0 + 1
        if not user32.RegisterHotKey(self._window, number, flags | 0x4000, found[0]):       # 0x4000 = once per press
            log.info("the hotkey %s is taken: error %d", combo, ctypes.get_last_error())
            return False
        if old:
            user32.UnregisterHotKey(self._window, old[0])
        self._hotkeys[name] = (number, flags, found[0])
        return True

    def _set_guard(self, on: bool) -> None:
        if on == self._guarding:
            return
        flags, target = (0x100, self._window) if on else (1, None)      # even in the background; or no more at all
        devices = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(1, 2, flags, target), RAWINPUTDEVICE(1, 6, flags, target))
        if not user32.RegisterRawInputDevices(devices, 2, ctypes.sizeof(RAWINPUTDEVICE)):
            log.error("raw input %s failed: error %d", on, ctypes.get_last_error())
        if on:
            self._grace_until = time.monotonic() + 0.7
            self._movement.reset(windows.pointer(), self._hands.moves if self._hands else 0)
            # The Enter that started the task may still be down; its repeats are no reason to pause.
            self._held = {key for key in range(8, 255) if user32.GetAsyncKeyState(key) & 0x8000}
            user32.SetTimer(self._window, 1, int(POLL * 1000), None)
        else:
            user32.KillTimer(self._window, 1)
        self._guarding = on

    def _input(self, handle: int) -> None:
        self._raw_size.value = ctypes.sizeof(RAWINPUT)
        got = user32.GetRawInputData(handle, 0x10000003, ctypes.byref(self._raw), ctypes.byref(self._raw_size),
                                     ctypes.sizeof(RAWINPUTHEADER))
        if got in (0, 0xFFFFFFFF):
            return
        now, raw = time.monotonic(), self._raw
        if raw.header.dwType == MOUSE:
            mouse = raw.data.mouse
            press = mouse.usButtonFlags & BUTTON_DOWN
            if self._is_ours(now, raw.header.hDevice, mouse.ulExtraInformation, bool(press)):
                return
            if press:
                spot = windows.pointer()
                top = windows.root_at(*spot) if spot else 0
                if not (top and windows.is_ours(top)):              # a click on the orb is for the orb to deal with
                    self._tell(self._on_user, "click")
            elif mouse.usButtonFlags & WHEEL:
                self._report_move(now, self._movement.nudge(now, 150, 0))
            elif self._hands and self._hands.moving and not mouse.usFlags & 1:      # 1 = positions, not steps
                self._report_move(now, self._movement.nudge(now, mouse.lLastX, mouse.lLastY))
            if now - self._polled_at > POLL * 1.5:                  # a fast mouse can keep the timer from firing
                self._poll(now)
        elif raw.header.dwType == KEYBOARD:
            keyboard = raw.data.keyboard
            if keyboard.Flags & 1:                                  # coming up
                self._held.discard(keyboard.VKey)
            elif (keyboard.VKey not in self._held
                  and not self._is_ours(now, raw.header.hDevice, keyboard.ExtraInformation, True)):
                self._held.add(keyboard.VKey)
                self._key(keyboard.VKey)

    def _is_ours(self, now: float, device: int | None, mark: int, matters: bool = False) -> bool:
        """What we send is marked. A click or a key without the mark is the user's, whatever Windows says about the device:
        touchpads and remote control have none either. Only for movement, or on a PC where marks get lost, does the time count."""
        if mark == MARK:
            self._marks_work = True
            return True
        if matters and self._marks_work:
            return False
        return not device and self._hands is not None and now - self._hands.last_input < 1.0

    def _key(self, key: int) -> None:
        if key == ESCAPE:
            self._tell(self._on_user, "escape")
            return
        if key in IGNORED or any(key == known[2] and self._modifiers() == known[1] for known in self._hotkeys.values()):
            return
        front = user32.GetForegroundWindow()
        if not (front and windows.is_ours(front)):                  # typing into our own window is talking to us
            self._tell(self._on_user, "key")

    @staticmethod
    def _modifiers() -> int:
        return sum(flag for flag, keys in ((1, (0x12,)), (2, (0x11,)), (4, (0x10,)), (8, (0x5B, 0x5C)))
                   if any(user32.GetAsyncKeyState(k) & 0x8000 for k in keys))

    def _poll(self, now: float) -> None:
        self._polled_at = now
        hands = self._hands
        before = (hands.moving, hands.moves) if hands else (False, 0)
        spot, put = windows.pointer(), hands.put if hands else None
        after = (hands.moving, hands.moves) if hands else (False, 0)
        ours = before[0] or after[0] or before != after             # it moved under our own hands while we looked
        if now < self._grace_until:
            self._movement.reset(spot, after[1])
            return
        self._report_move(now, self._movement.sample(now, spot, put, after[1], ours))

    def _report_move(self, now: float, really: bool) -> None:
        if really and now >= self._grace_until:
            self._tell(self._on_user, "move")
