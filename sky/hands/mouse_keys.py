"""The mouse and keyboard: moves you can follow, clicks that register, and nothing left held down, ever."""
from __future__ import annotations

import ctypes
import logging
import math
import re
import time
from collections.abc import Callable, Iterator

from ..contracts import DesktopError
from ..control import Control
from . import windows
from .win32 import INPUT, MARK, user32

log = logging.getLogger("sky.hands")

BLOCKED = ("Windows blocked the mouse and keyboard just now, most likely because of an administrator prompt or the "
           "lock screen.")

# --- key names ----------------------------------------------------------------------------------------

MODIFIERS = {"ctrl": (0x11, False), "alt": (0x12, False), "shift": (0x10, False), "win": (0x5B, True),
             "altgr": (0xA5, True)}
KEYS = {                # name: (virtual key, whether it is an "extended" key)
    "enter": (0x0D, False), "escape": (0x1B, False), "tab": (0x09, False), "space": (0x20, False),
    "backspace": (0x08, False), "delete": (0x2E, True), "insert": (0x2D, True), "home": (0x24, True),
    "end": (0x23, True), "pageup": (0x21, True), "pagedown": (0x22, True), "left": (0x25, True), "up": (0x26, True),
    "right": (0x27, True), "down": (0x28, True), "capslock": (0x14, False), "numlock": (0x90, True),
    "scrolllock": (0x91, False), "printscreen": (0x2C, True), "pause": (0x13, False), "menu": (0x5D, True),
    "volumemute": (0xAD, True), "volumedown": (0xAE, True), "volumeup": (0xAF, True), "nexttrack": (0xB0, True),
    "previoustrack": (0xB1, True), "stopmedia": (0xB2, True), "playpause": (0xB3, True), "browserback": (0xA6, True),
    "browserforward": (0xA7, True), "browserrefresh": (0xA8, True), "browserhome": (0xAC, True),
    "multiply": (0x6A, False), "add": (0x6B, False), "subtract": (0x6D, False), "decimal": (0x6E, False),
    "divide": (0x6F, True), "numpadenter": (0x0D, True),
    **{f"f{n}": (0x6F + n, False) for n in range(1, 25)}, **{f"numpad{n}": (0x60 + n, False) for n in range(10)},
}
ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "ctr": "ctrl", "strg": "ctrl", "lctrl": "ctrl", "rctrl": "ctrl",
    "leftctrl": "ctrl", "rightctrl": "ctrl", "leftcontrol": "ctrl", "rightcontrol": "ctrl", "cmd": "ctrl",
    "command": "ctrl", "option": "alt", "opt": "alt", "lalt": "alt", "leftalt": "alt", "ralt": "altgr",
    "rightalt": "altgr", "altgraph": "altgr", "lshift": "shift", "rshift": "shift", "leftshift": "shift",
    "rightshift": "shift", "windows": "win", "window": "win", "super": "win", "meta": "win", "lwin": "win",
    "rwin": "win", "leftwin": "win", "winkey": "win", "windowskey": "win", "start": "win",
    "return": "enter", "ret": "enter", "newline": "enter", "esc": "escape", "spacebar": "space", "bksp": "backspace",
    "back": "backspace", "bs": "backspace", "del": "delete", "ins": "insert", "pgup": "pageup", "pgdn": "pagedown",
    "pgdown": "pagedown", "pagedn": "pagedown", "prior": "pageup", "next": "pagedown", "arrowleft": "left",
    "arrowright": "right", "arrowup": "up", "arrowdown": "down", "leftarrow": "left", "rightarrow": "right",
    "uparrow": "up", "downarrow": "down", "caps": "capslock", "prtsc": "printscreen", "prtscn": "printscreen",
    "prtscr": "printscreen", "print": "printscreen", "snapshot": "printscreen", "break": "pause", "apps": "menu",
    "contextmenu": "menu", "application": "menu", "mute": "volumemute", "volup": "volumeup", "voldown": "volumedown",
    "mediaplaypause": "playpause", "play": "playpause", "medianext": "nexttrack", "mediaprevious": "previoustrack",
    "mediastop": "stopmedia", "plus": "+", "minus": "-", "hyphen": "-", "dash": "-", "equals": "=", "equal": "=",
    "comma": ",", "period": ".", "dot": ".", "slash": "/", "forwardslash": "/", "backslash": "\\", "semicolon": ";",
    "colon": ":", "quote": "'", "apostrophe": "'", "doublequote": '"', "backtick": "`", "grave": "`", "tilde": "~",
    "leftbracket": "[", "rightbracket": "]", "bracketleft": "[", "bracketright": "]", "underscore": "_",
    "asterisk": "*", "star": "*", "hash": "#", "questionmark": "?", "numpadadd": "add", "numpadplus": "add",
    "numpadsubtract": "subtract", "numpadminus": "subtract", "numpadmultiply": "multiply", "numpaddivide": "divide",
    "numpaddecimal": "decimal", "numenter": "numpadenter", **{f"num{n}": f"numpad{n}" for n in range(10)},
}
# These sit on the same virtual key whatever the keyboard layout.
FIXED = {"+": 0xBB, "=": 0xBB, "-": 0xBD, ",": 0xBC, ".": 0xBE}


def _key_name(part: str) -> str | None:
    if len(part) == 1:
        return part if part.isprintable() and part != " " else None
    name = re.sub(r"(?<=\w)[\s_-]+(?=\w)|_", "", part)
    name = re.sub(r"key$", "", name) or name
    name = ALIASES.get(name, name)
    return name if name in KEYS or name in MODIFIERS or len(name) == 1 else None


def parse_keys(text: str) -> tuple[list[str], str]:
    """'Ctrl + Shift+S' -> (['ctrl', 'shift'], 's'). The names are this module's own, whatever alias came in.

    A modifier on its own is the key itself: 'win' -> ([], 'win').
    """
    raw = " ".join(str(text).split()).lower() or ("space" if text == " " else "")
    text = windows.clean(raw, 60)                       # for the messages
    if not raw:
        raise DesktopError("No key was given.")
    tight = re.sub(r"\s*\+\s*", "+", raw)
    if tight == "+" or tight.endswith("++"):
        parts = [*filter(None, tight[:-2].split("+")), "+"]
    else:
        parts = tight.split("+")
    pieces = re.sub(r"-+$", "", raw).split("-")
    if len(parts) == 1 and len(raw) > 1 and _key_name(raw) is None and _key_name(pieces[0]) in MODIFIERS:
        parts = [*pieces, "-"] if raw.endswith("--") else pieces        # "ctrl-s"
    names = [_key_name(part) for part in parts]
    unknown = [f'"{part}"' for part, name in zip(parts, names) if name is None]
    if unknown == ['""']:
        raise DesktopError(f'There is a key missing in "{text}".')
    if unknown:
        what = "There is no key called " + unknown[0] if len(unknown) == 1 else (
            "There are no keys called " + ", ".join(unknown[:-1]) + " and " + unknown[-1])
        raise DesktopError(what + ("." if len(parts) == 1 else f' (in "{text}").'))
    mods = list(dict.fromkeys(name for name in names if name in MODIFIERS))
    mains = [name for name in names if name not in MODIFIERS]
    if len(mains) > 1:
        raise DesktopError(f'"{text}" has more than one main key; press them one after the other instead.')
    if not mains:
        return mods[:-1], mods[-1]
    if mains[0] == "delete" and {"ctrl", "alt"} <= set(mods):
        raise DesktopError("Windows keeps Ctrl+Alt+Delete for itself, so no program can press it.")
    return mods, mains[0]


def find_key(name: str, layout: int | None, alone: bool) -> tuple[int, bool, list[str]] | None:
    """(virtual key, extended, extra modifiers) for a name from parse_keys. None when the keyboard has no such key."""
    known = KEYS.get(name) or MODIFIERS.get(name)
    if known:
        return *known, []
    if not alone:
        if name in FIXED:
            return FIXED[name], False, []
        if name.isascii() and name.isalnum():
            return ord(name.upper()), False, []         # shortcuts go by the key, not by what it types
    found = user32.VkKeyScanExW(name, layout)
    if found == -1:
        return None
    key, state = found & 0xFF, found >> 8 & 0xFF
    if state & 6:                                       # needs AltGr: fine to type, useless in a shortcut
        return None
    return key, False, ["shift"] if state & 1 else []


# --- typing -------------------------------------------------------------------------------------------

def tidy_text(text: str) -> str:
    """Line breaks as single \\n, no other control characters, no broken halves of characters."""
    text = re.sub("\r\n|[\r\x85\u2028\u2029]", "\n", text)
    text = "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and not 0x7F <= ord(c) < 0xA0))
    return text.encode("utf-16-le", "ignore").decode("utf-16-le")


def batches(text: str, size: int = 8) -> Iterator[str]:
    """Small pieces to send at once. Enter and Tab go alone, because they may move the focus somewhere else; emoji
    too, because Qt programs handle those ahead of the ordinary letters still waiting in line."""
    batch = ""
    for char in text:
        if char in "\n\t" or ord(char) > 0xFFFF:
            if batch:
                yield batch
            yield char
            batch = ""
        else:
            batch += char
            if len(batch) == size:
                yield batch
                batch = ""
    if batch:
        yield batch


def ease(t: float) -> float:
    """Slow, quick, slow."""
    return t * t * (3 - 2 * t)


def absolute(x: int, y: int, left: int, top: int, width: int, height: int) -> tuple[int, int]:
    """A pixel in the 0-65535 units SendInput wants, rounded so that Windows lands on exactly that pixel."""
    return (((x - left) * 65536 + width - 1) // max(width, 1), ((y - top) * 65536 + height - 1) // max(height, 1))


# --- the hands ----------------------------------------------------------------------------------------

MOVE, WHEEL, HWHEEL, VIRTUAL, ABSOLUTE = 0x0001, 0x0800, 0x1000, 0x4000, 0x8000
BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}     # down, up
# the keys that write something or move the cursor in a text
WRITES = (0x08, 0x09, 0x0D, 0x20, *range(0x21, 0x29), 0x2E, *range(0x30, 0x5B), *range(0x60, 0x70), *range(0xBA, 0xC1), *range(0xDB, 0xE0), 0xE2)
WHEELS = {"up": (WHEEL, 120), "down": (WHEEL, -120), "right": (HWHEEL, 120), "left": (HWHEEL, -120)}
EXTENDED, KEY_UP, UNICODE = 1, 2, 4


class Hands:
    """Sends the input. The watcher reads the four public fields to tell our movements from the user's."""

    def __init__(self, control: Control) -> None:
        self.control = control
        self.moving = False                             # the pointer is ours right now
        self.put: tuple[int, int] | None = None         # where we last left it
        self.moves = 0                                  # how often we have put it somewhere
        self.last_input = 0.0                           # time.monotonic() of the last thing we sent
        self._down: list[tuple[str, INPUT]] = []        # what is held, with the event that lets it go
        self._clicked = (0.0, 0, 0)

    # --- mouse ---

    # `ready` is called at the last moment, with the pointer in place. It raises when we had better not.

    def click(self, x: int, y: int, button: str, count: int, ready: Callable[[], None]) -> None:
        if button not in BUTTONS:
            raise DesktopError(f'There is no mouse button called "{button}".')
        self._get_ready()
        self.move(x, y)
        pause = user32.GetDoubleClickTime() / 1000 or 0.5
        when, last_x, last_y = self._clicked
        if abs(last_x - x) < 8 and abs(last_y - y) < 8:
            self._nap(when + pause + 0.03 - time.monotonic())       # or two clicks turn into a double click
        self._nap(0.03)                                             # let the thing light up under the pointer
        ready()
        for n in range(min(max(count, 1), 3)):
            if n:
                time.sleep(min(0.07, pause / 4))
            there = windows.pointer()
            if there is None or not self.control.goes_on and max(abs(there[0] - x), abs(there[1] - y)) > 3:
                raise DesktopError("The mouse was moved at the last moment, so nothing was clicked.")
            try:
                self._press_button(button, (x, y))
                time.sleep(0.03)                                    # games and Unity look once per frame
                self._lift((x, y))
            finally:
                self.release()
        self._clicked = time.monotonic(), x, y

    def drag(self, x1: int, y1: int, x2: int, y2: int, ready: Callable[[], None]) -> None:
        self._get_ready()
        self.move(x1, y1)
        self._nap(0.05)
        ready()
        distance = math.hypot(x2 - x1, y2 - y1)
        steps = int(min(max(distance / 10, 12), 60))
        self.moving = True
        try:
            self._press_button("left")
            self._nap(0.08)
            for n in range(1, steps + 1):
                t = ease(n / steps)
                self._place(round(x1 + (x2 - x1) * t), round(y1 + (y2 - y1) * t))
                self._nap(0.011)
            self._nap(0.1)                                          # let the target notice
        except BaseException:
            if self._down:                                          # Esc first, or it gets dropped right here
                try:
                    key, extended = KEYS["escape"]
                    self._send(_key(key, 1, 0), _key(key, 1, KEY_UP))
                    time.sleep(0.03)
                except DesktopError:
                    pass
            raise
        finally:
            self.release()
            self._landed()

    def scroll(self, x: int, y: int, direction: str, notches: int, ready: Callable[[], None]) -> None:
        if direction not in WHEELS:
            raise DesktopError(f'"{direction}" is not a direction to scroll in; use up, down, left or right.')
        self._get_ready()
        self.move(x, y)
        flag, amount = WHEELS[direction]
        for _ in range(min(max(abs(int(notches)), 1), 50)):
            self._nap(0.02)
            ready()
            self._send(*([self._to(x, y)] if self.control.goes_on else []), _mouse(flag, data=amount))

    def move(self, x: int, y: int) -> None:
        """Glide there: quick, but slow enough to follow."""
        start = windows.cursor()
        distance = math.hypot(x - start[0], y - start[1])
        self.moving = True
        try:
            if distance > 3:
                steps, seconds = 7, 0.05 + 0.03 * min(distance / 1500, 1)
                for n in range(1, steps):
                    t = ease(n / steps)
                    self._place(round(start[0] + (x - start[0]) * t), round(start[1] + (y - start[1]) * t))
                    self._nap(seconds / steps)
            for _ in range(4):
                self._place(x, y)
                time.sleep(0.004)
                now = windows.pointer()
                if now is None:
                    raise DesktopError(BLOCKED)
                if abs(now[0] - x) <= 1 and abs(now[1] - y) <= 1:
                    return
                self.control.check()                                # the user may be pulling the other way
                time.sleep(0.01)
            if not (self.control.goes_on and windows.lets_pointer(x, y)):       # then the click takes the pointer along
                raise DesktopError("The pointer won't go there; the screen may have changed, or a game is holding the mouse.")
        finally:
            self._landed()

    def _place(self, x: int, y: int) -> None:
        self._send(self._to(x, y))

    @staticmethod
    def _to(x: int, y: int) -> INPUT:
        left, top, width, height = (user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))   # all monitors together
        dx, dy = absolute(x, y, left, top, width, height)
        return _mouse(MOVE | ABSOLUTE | VIRTUAL, dx, dy)

    def _landed(self) -> None:
        self.put = windows.pointer() or self.put
        self.moves += 1
        self.moving = False

    def _press_button(self, button: str, at: tuple[int, int] | None = None) -> None:
        """With `at`, the pointer goes there in the same breath, so a hand on the mouse can't shift the click."""
        if user32.GetSystemMetrics(23) and button != "middle":      # left-handed: Windows swaps the two for us
            button = {"left": "right", "right": "left"}[button]
        down, up = BUTTONS[button]
        self._hold(button, _mouse(down), _mouse(up), *([self._to(*at)] if at else []))

    def _lift(self, at: tuple[int, int]) -> None:
        for item in reversed(self._down[:]):
            self._send(self._to(*at), item[1])
            self._down.remove(item)

    # --- keyboard ---

    def type_text(self, text: str, window: int = 0, clear: bool = False) -> None:
        """Put text where the cursor is, or in place of everything that's there.

        Windows' own edit boxes get it handed over, a little at a time. Everybody else gets key presses, slowly if it is
        one of the programs that mix them up: Notepad in Windows 11 makes "ttttttt" out of what comes too fast.
        """
        text = tidy_text(text)
        self._get_ready()
        self._let_go_of_keys()
        window, self._done, self._all = self._front_for_keys("typed", window), 0, len(text)
        box = windows.edit_box(window)
        if box and box.secret:
            raise DesktopError("That's a password box, and only the user fills those in.")
        if box and box.locked:
            raise DesktopError("The text in that box can't be changed.")
        if box and (box.lines or clear):
            whole = text if box.lines else text.split("\n")[0].split("\t")[0]
            if not box.digits and self._hand_over(window, box, whole, clear):
                text, clear = text[len(whole):], False
        if clear:
            self.press("ctrl+a", window)
            if not text:
                self.press("backspace", window)     # never "delete": if this isn't a text box after all, that deletes files
        for part in re.split(r"([\n\t])", text):
            box = windows.edit_box(window) if part not in ("", "\n", "\t") else None
            if not (box and not (box.digits or box.locked or box.secret) and self._hand_over(window, box, part)):
                self._key_in(window, part)

    def _key_in(self, window: int, text: str) -> None:
        slow = bool(text) and windows.reads_slowly(window)
        for batch in batches(text, 1 if slow else 8):
            self._still_there(window)
            if batch in "\n\t":
                self.tap("enter" if batch == "\n" else "tab")
                time.sleep(0.03)
            else:
                emoji = ord(batch[0]) > 0xFFFF
                if emoji:
                    self._catch_up(window)
                self._send(*(_key(0, unit, UNICODE | flag) for unit in _units(batch) for flag in (0, KEY_UP)))
                time.sleep(0.05 if emoji else 0.02 if slow else 0.012)
            self._done += len(batch)

    def _hand_over(self, window: int, box: windows.Box, text: str, clear: bool = False) -> bool:
        """Give an edit box its text as a message. False when it doesn't take any."""
        self._nap(max(self.last_input + 0.15 - time.monotonic(), 0))    # a message overtakes keys that are still on their way
        self._catch_up(window)
        size = max(12, -(-len(text) // 25))                             # still looks like typing, and few steps to undo
        for n in range(0, len(text) or 1, size):
            self._still_there(window)
            if n == 0 and clear and windows.tell_box(box, "select", 0, -1) is None:
                return False
            if windows.tell_box(box, "replace", 1, text[n:n + size].replace("\n", "\r\n")) is None or (
                    n == 0 and text.strip() and not windows.tell_box(box, "length")):
                if n:
                    raise DesktopError(f"The program stopped taking text after {self._done} of {self._all} characters.")
                return False
            self._done += len(text[n:n + size])
            self._nap(0.015)
        windows.tell_box(box, "show")
        return True

    def _still_there(self, window: int) -> None:
        self.control.check()
        front = user32.GetForegroundWindow()
        if not front:                               # nothing for a moment while windows change places
            self._nap(0.1)
            front = user32.GetForegroundWindow()
        if front != window:
            raise DesktopError(f"Another window came to the front after {self._done} of {self._all} characters, "
                               "so typing stopped there.")

    def _catch_up(self, window: int) -> None:
        """Wait until a program has taken in everything so far: it answers at once, a few times in a row."""
        end, prompt = time.monotonic() + 5, 0
        while prompt < 3 and time.monotonic() < end:
            prompt = prompt + 1 if windows.keeps_up(window) else 0
            self._nap(0.03)

    def press(self, keys: str, window: int = 0) -> None:
        mods, main = parse_keys(keys)
        self._get_ready()
        window = self._front_for_keys("pressed", window, needed=False)
        layout = user32.GetKeyboardLayout(windows.process_of(window)[1] if window else 0)
        found = find_key(main, layout, alone=not mods)
        if found is None:
            if mods or len(main) != 1:
                raise DesktopError(f'This keyboard has no "{main}" key to use in "{keys}".')
            self._send(*(_key(0, unit, UNICODE | flag) for unit in _units(main) for flag in (0, KEY_UP)))
            return
        key, extended, extra = found
        try:
            for name in dict.fromkeys(mods + extra):
                self._hold_key(name, *MODIFIERS[name], layout)
                self._nap(0.015)
            self._hold_key(main, key, extended, layout)
            time.sleep(0.03)
            self._let_go(main)
            time.sleep(0.03 if mods else 0)                         # Alt+Tab needs a moment before Alt comes up
        finally:
            self.release()

    def tap(self, name: str) -> None:
        """One plain key, quickly."""
        key, extended = KEYS[name]
        try:
            self._hold_key(name, key, extended, None)
        finally:
            self.release()

    def delete(self, count: int, window: int) -> None:
        """So many characters before the cursor."""
        self._get_ready()
        self._front_for_keys("deleted", window)
        for n in range(count):
            self._still_there(window) if n % 16 == 0 else None
            self.tap("backspace")
            time.sleep(0.004)
        self._catch_up(window)

    # --- shared ---

    def release(self) -> bool:
        """Let go of everything, last pressed first. What Windows refuses now is tried again next time."""
        for item in reversed(self._down[:]):
            try:
                self._send(item[1])
            except DesktopError:
                log.warning("could not let go of %s yet", item[0])
                return False
            self._down.remove(item)
        return True

    def _let_go(self, name: str) -> None:
        for item in [item for item in self._down if item[0] == name]:
            self._send(item[1])
            self._down.remove(item)

    def _hold(self, name: str, down: INPUT, up: INPUT, *before: INPUT) -> None:
        self._down.append((name, up))                   # first, so that it's let go whatever happens next
        self._send(*before, down)

    def _hold_key(self, name: str, key: int, extended: bool, layout: int | None) -> None:
        scan = user32.MapVirtualKeyExW(key, 0, layout or user32.GetKeyboardLayout(0)) & 0xFF
        flags = EXTENDED if extended else 0
        self._hold(name, _key(key, scan, flags), _key(key, scan, flags | KEY_UP))

    def _send(self, *events: INPUT) -> None:
        self.last_input = time.monotonic()
        sent = user32.SendInput(len(events), (INPUT * len(events))(*events), ctypes.sizeof(INPUT))
        self.last_input = time.monotonic()
        if sent != len(events):
            if sent % 2:                                # stopped between a key's down and its up
                user32.SendInput(1, ctypes.byref(events[sent]), ctypes.sizeof(INPUT))
            raise DesktopError(BLOCKED)

    def _nap(self, seconds: float) -> None:
        """Sleep, but wake up for stop and pause."""
        self.control.check()
        if seconds > 0.04:
            self.control.sleep(seconds)
        elif seconds > 0:
            time.sleep(seconds)
            self.control.check()

    def _get_ready(self) -> None:
        """Wait for the user to let go of Ctrl, Alt, Shift and Win, or our clicks and keys would mean something else."""
        if self._down and not self.release():
            raise DesktopError(BLOCKED)
        held = _held()
        end = time.monotonic() + 1.5
        while held and time.monotonic() < end:
            self._nap(0.03)
            held = _held()
        if held:                                        # maybe stuck: Windows missed it coming up
            self._send(*(_key(key, user32.MapVirtualKeyExW(key, 0, None) & 0xFF, KEY_UP | (key in (0x5B, 0x5C)))
                         for key in held))
            time.sleep(0.12)                            # a key that is really down says so again by now
            held = _held()
        if held:
            names = {0x10: "Shift", 0x11: "Ctrl", 0x12: "Alt"}
            raise DesktopError(f"The {names.get(held[0], 'Windows')} key is being held down, so nothing was done.")

    def _let_go_of_keys(self) -> None:
        """Whoever goes on playing may hold a key down, and it would end up in the text."""
        end = time.monotonic() + 8
        while self.control.goes_on and any(user32.GetAsyncKeyState(key) & 0x8000 for key in WRITES):
            if time.monotonic() > end:
                raise DesktopError("The user is holding a key down, so nothing was typed. It would have ended up in the text.")
            self._nap(0.05)

    def _front_for_keys(self, verb: str, wanted: int = 0, needed: bool = True) -> int:
        window = user32.GetForegroundWindow() or 0
        if wanted:
            front = windows.front_window()              # what a person would call the window in front
            if front is None or front.handle != wanted:
                raise DesktopError(f"Another window has come to the front, so nothing was {verb}.")
            if not windows.has_keyboard(wanted):        # nobody has it, or our own window does, or one that can't be seen
                windows.focus(wanted)
                end = time.monotonic() + 0.6
                while not windows.has_keyboard(wanted) and time.monotonic() < end:
                    self._nap(0.05)
                window = user32.GetForegroundWindow() or 0
                if needed and not windows.has_keyboard(wanted):
                    raise DesktopError(f"That window doesn't take the keyboard right now, so nothing was {verb}.")
        if not window:
            if needed:
                raise DesktopError(f"No window is in front, so nothing was {verb}.")
            return 0
        if windows.is_ours(window):
            raise DesktopError(f"Sky's own window is in front, so nothing was {verb}.")
        if windows.describe(window).elevated:
            raise DesktopError("The window in front runs as administrator, so Windows blocks our keyboard and "
                               f"nothing was {verb}.")
        return window


def _held() -> list[int]:
    return [key for key in (0x11, 0x12, 0x10, 0x5B, 0x5C) if user32.GetAsyncKeyState(key) & 0x8000]


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    event = INPUT(type=0)
    event.mi.dx, event.mi.dy, event.mi.mouseData = dx, dy, data & 0xFFFFFFFF
    event.mi.dwFlags, event.mi.dwExtraInfo = flags, MARK
    return event


def _key(key: int, scan: int, flags: int) -> INPUT:
    event = INPUT(type=1)
    event.ki.wVk, event.ki.wScan, event.ki.dwFlags, event.ki.dwExtraInfo = key, scan, flags, MARK
    return event


def _units(text: str) -> list[int]:
    """UTF-16 code units: two for characters like emoji."""
    data = text.encode("utf-16-le")
    return [int.from_bytes(data[n:n + 2], "little") for n in range(0, len(data), 2)]
