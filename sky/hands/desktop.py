"""The eyes and hands the agent uses: looks at the desktop, clicks, types, opens and switches."""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from typing import NamedTuple

import numpy as np

from .. import store
from ..config import Settings
from ..contracts import DesktopError, Element, Facts, Rect, Screen, changed, copies
from ..control import Control
from ..dictation import joined
from . import clipboard, direct, elements, screen, windows
from .apps import Apps, clean_quote, pick_window
from .files import OURS, Files
from .mouse_keys import Hands
from .win32 import prepare_thread, user32

log = logging.getLogger("sky.hands")
WAKING = 0.8            # seconds a program gets to say where the cursor is, if at first it's nowhere to write


def _close_up(layers: list[Rect], monitor: Rect) -> Rect | None:
    """The part of the monitor worth showing: the window with its menus and a little around it, bigger and for less money.
    None when that is most of the monitor anyway."""
    layers = [r for r in layers if r.width > 0 and r.height > 0]
    if not layers:
        return None
    left, top = min(r.left for r in layers) - 12, min(r.top for r in layers) - 12
    right, bottom = max(r.right for r in layers) + 12, max(r.bottom for r in layers) + 12
    view = Rect(left, top, right, bottom).overlap(monitor)
    if view is None or view.width < 200 or view.height < 120:
        return None
    return view if view.width * view.height < 0.7 * monitor.width * monitor.height else None


def _still_reads(there: str, text: str) -> bool:
    """Whether what stands in front of the cursor ends with this text. Word likes to put in other quotes and capitals."""
    there = re.sub("\r\n|[\r\v\f\x85\u2028\u2029]", "\n", there.replace("\ufe0f", "").replace("\xa0", " "))[-len(text):]
    plain = str.maketrans("‘’“”„", "''\"\"\"")
    return len(there) == len(text) and sum(a == b for a, b in zip(there.lower().translate(plain), text.lower().translate(plain))) >= .8 * len(text)


class _Glimpse(NamedTuple):
    """The window in front and its menus at one moment, and nothing of what goes on around it."""
    window: int
    monitor: Rect
    tiny: bytes


class WindowsDesktop:
    """Make it anywhere, use it on one thread at a time. `cover` lists the places to paint over in pictures."""

    def __init__(self, control: Control, settings: Settings, cover: Callable[[], list[Rect]] | None = None) -> None:
        self._control, self._settings, self._cover = control, settings, cover
        self.hands = Hands(control)                     # the watcher asks it where it left the pointer
        self._reader = elements.Reader()
        self._apps = Apps(control)
        self._files = Files(control.check)
        self._camera = screen.Camera()
        self._last: Screen | None = None
        self._was: _Glimpse | None = None               # right before the last thing we did
        self._dictated = 0, 0.0                         # into which window, and when that was

    def warm_up(self) -> None:
        """Get everything slow ready in the background: UI Automation and the list of apps. Call it from anywhere."""
        self._reader.warm_up()
        self._apps.warm_up()

    # --- eyes ---

    def look(self, picture: bool, whole: bool = False, once_more: bool = True) -> Screen:
        started = time.monotonic()
        self._begin()
        reason = windows.blocked()
        front = None if reason else windows.front_window()
        monitor = windows.monitor_for(front) if front else windows.monitor_at(*windows.cursor())
        if reason:
            return self._saw(Screen(None, monitor=monitor, elements_ok=False, blocked=reason))
        layers = [*windows.popups_of(front), front] if front else []
        others = tuple(w for w in windows.visible_windows() if all(w.handle != layer.handle for layer in layers))
        clips = [layer.rect.overlap(monitor) or Rect(0, 0, 0, 0) for layer in layers]
        readable = front is not None and not front.elevated
        job = self._reader.begin([(w.handle, w.kind, clip) for w, clip in zip(layers, clips)]) if readable else None
        try:
            pixels = self._grab(monitor)
            tiny = screen.fingerprint(pixels)
            if front:
                tiny = screen.only(tiny, monitor, [*clips, *(w.rect for w in others)])
            view = None if whole or not picture else _close_up(clips, monitor)
            shown = pixels if view is None else np.ascontiguousarray(
                pixels[view.top - monitor.top:view.bottom - monitor.top, view.left - monitor.left:view.right - monitor.left])
            jpeg = screen.jpeg(shown, self._settings.picture_side) if picture else None
        except screen.Blind as error:
            log.info("no picture: %s", error)
            return self._saw(Screen(front, others, monitor=monitor, elements_ok=False,
                                    blocked=windows.blocked() or windows.HIDDEN))
        seen = time.monotonic()
        raws = self._reader.finish(job, front.handle, self._control) if front else []
        if raws is None and readable and once_more and self.front_handle() != front.handle:
            return self.look(picture, whole, False)     # that window closed while we were looking at it
        found = () if raws is None else elements.boil_down(
            raws, clips, lambda rect, layer: windows.showing(rect, layers[layer].handle))
        log.info("looked: %d controls, picture %.0f ms, all %.0f ms", len(found), (seen - started) * 1000,
                 (time.monotonic() - started) * 1000)
        return self._saw(Screen(front, others, found, monitor, jpeg, tiny, raws is not None, view=view))

    def read(self) -> str:
        self._begin()
        front = windows.front_window()
        return self._reader.read(front.handle, self._control) if front and not front.elevated else ""

    def selected(self, copy: bool = False) -> str:
        """The text that is marked in the window in front, "" for none. copy: if the program doesn't say, copy it like anybody
        would, and put back what was on the clipboard. For that somebody has to be sure that there is something marked."""
        self._begin()
        front = windows.front_window()
        if front is None or front.elevated:
            return ""
        found = self._reader.at_cursor(front.handle, self._control)
        if found.secret or found.marked is not None or not copy or not copies(front.app, front.kind) or windows.playing():
            return found.marked or ""
        return clipboard.borrow(lambda: self.hands.press("ctrl+c", front.handle), front.handle).strip()

    def ready_to_write(self) -> None:
        """Somebody is about to dictate, into the window that is in front now."""
        self._dictated = window, _ = self.front_handle(), time.monotonic()
        window and self._reader.at_cursor(window, self._control)        # browsers begin to tell what is where when they are asked for the first time

    def _writing_in(self) -> int:
        """The window that gets the words. They may go to another one, but one that has come up by itself gets nothing."""
        front, (window, at) = windows.front_window(), self._dictated
        if front is None:
            raise DesktopError("There's no window here that I could write in.")
        if window and front.handle != window and not self._touched_since(at):
            raise DesktopError("Another window has come up, so I've stopped writing.")
        return 0 if front.elevated else front.handle

    @staticmethod
    def _touched_since(at: float) -> bool:
        """Whether somebody has used the mouse or the keyboard, other than us."""
        return windows.idle_for() < time.monotonic() - at - .1

    def dictate(self, text: str, last: str = "") -> str:
        """Type what somebody says, wherever the cursor is. last is what they said before, for the space between the two, in case
        the program doesn't tell what is there. Returns what was typed."""
        self._begin(acting=True)
        window = self._writing_in()
        found, end = self._reader.at_cursor(window, self._control) if window else elements.Cursor(), time.monotonic() + WAKING
        while found.nowhere and time.monotonic() < end:
            self._control.sleep(.1)
            found = self._reader.at_cursor(window, self._control)
        if found.secret:
            raise DesktopError("That's a password box, and only you fill those in.")
        if found.nowhere:
            raise DesktopError("Click into a text box first, then I can write there.")
        text = joined(last if found.before is None or found.marked else found.before, text)
        self.hands.type_text(text, window)
        self._dictated = window, time.monotonic()
        return text

    def end_line(self, send: bool) -> None:
        """A new line, or Enter. That one only where the words went, because elsewhere it may say yes to something."""
        self._begin(acting=True)
        window = self._writing_in()
        if send and self._dictated[0] not in (0, window):
            raise DesktopError("You've gone to another window since, so I haven't pressed Enter.")
        self.hands.press("enter" if send else "shift+enter", window)
        self._dictated = window, time.monotonic()

    def take_back(self, text: str) -> bool:
        """Delete what was dictated last. Not if somebody has touched anything since, or if something else stands there by now."""
        self._begin(acting=True)
        (window, at), text = self._dictated, text.replace("\ufe0f", "")
        if window != self.front_handle() or self._touched_since(at):
            return False
        there = self._reader.at_cursor(window, self._control, len(text)).before
        if there is not None and not _still_reads(there, text):
            return False
        self.hands.delete(len(text), window)
        self._dictated = window, time.monotonic()
        return True

    def settle(self, timeout: float = 1.5, least: float = 0.2, beside: Rect | None = None) -> None:
        """Wait until the window in front has come to rest. First something has to come of what we did last, and not only
        at the button itself (`beside`), which lights up under any click. After two thirds of the time nothing will."""
        self._begin()
        start, before, was = time.monotonic(), None, self._was
        while True:
            began = time.monotonic()
            try:
                now = self._glimpse()
            except screen.Blind:
                return                                  # the next look says why
            waited = began - start
            if before and waited >= least and before[:2] == now[:2] and not changed(before.tiny, now.tiny):
                if (waited >= timeout * 2 / 3 or was is None or was[:2] != now[:2]
                        or changed(*(screen.without(g.tiny, g.monitor, beside) for g in (was, now)))):
                    return
            before = now
            if time.monotonic() - start >= timeout:
                return
            self._control.sleep(max(0.1 - (time.monotonic() - began), 0.01))

    def _glimpse(self) -> _Glimpse:
        front = windows.front_window()
        monitor = windows.monitor_for(front) if front else windows.monitor_at(*windows.cursor())
        tiny = screen.fingerprint(self._grab(monitor, everything=False))
        if front:
            tiny = screen.only(tiny, monitor, [front.rect, *(menu.rect for menu in windows.popups_of(front))])
        return _Glimpse(front.handle if front else 0, monitor, tiny)

    def element_at(self, x: int, y: int) -> Element | None:
        self._begin()
        top = windows.root_at(x, y)
        if not top or windows.is_ours(top) or user32.IsHungAppWindow(top) or windows.describe(top).elevated:
            return None
        raw, answered = self._reader.at(x, y, self._control)
        if raw:
            return elements.to_element(raw)
        return None if answered else self._remembered(x, y, top)

    def front_handle(self) -> int:
        front = windows.front_window()
        return front.handle if front else 0

    def _remembered(self, x: int, y: int, top: int) -> Element | None:
        """The same from the last look, for when Windows won't say. Only while that window is still the one there."""
        last = self._last
        if not last or not last.window or last.window.handle != top:
            return None
        under = [e for e in last.elements if e.rect.contains(x, y)]
        best = min(under, key=lambda e: (not e.clickable, e.rect.width * e.rect.height), default=None)
        return Element(0, best.role, best.name, best.rect, best.value, best.state, best.focused, best.password,
                       best.clickable) if best else None

    # --- hands ---

    def click(self, x: int, y: int, button: str = "left", count: int = 1, window: int = 0) -> None:
        self._begin(acting=True)
        self.hands.click(x, y, button, count, self._may_touch(x, y, window))

    def drag(self, x1: int, y1: int, x2: int, y2: int, window: int = 0) -> None:
        self._begin(acting=True)
        ready = self._may_touch(x1, y1, window)
        self._may_touch(x2, y2)
        self.hands.drag(x1, y1, x2, y2, ready)

    def scroll(self, x: int, y: int, direction: str, notches: int) -> None:
        self._begin(acting=True)
        self.hands.scroll(x, y, direction, notches, self._may_touch(x, y))

    def reveal(self, text: str, spot: tuple[int, int], down: bool) -> bool:
        self._begin(acting=True)
        front = windows.front_window()
        return bool(front and not front.elevated and self._reader.reveal(front.handle, text, spot, down, self._control))

    def type_text(self, text: str, window: int = 0, clear: bool = False) -> None:
        self._begin(acting=True)
        self.hands.type_text(text, window, clear)

    def press(self, keys: str, window: int = 0) -> None:
        self._begin(acting=True)
        self.hands.press(keys, window)

    # --- apps and windows ---

    def open_app(self, name: str) -> str:
        self._begin(acting=True)
        return self._apps.open(name)

    def has_app(self, name: str) -> str:
        return self._apps.surely(name)

    def open_url(self, url: str) -> None:
        self._begin(acting=True)
        self._apps.open_url(url)

    def switch_to(self, title: str) -> str:
        self._begin(acting=True)
        open_windows = windows.visible_windows(minimised=True)
        window = pick_window(title, open_windows)
        if window is None:
            names = ", ".join(f'"{clean_quote(w.title)}"' for w in open_windows[:3])
            raise DesktopError(f'No open window matches "{clean_quote(title)}"'
                               + (f"; there is {names}." if names else "."))
        if not windows.focus(window.handle):
            raise DesktopError(f'Windows would not bring "{clean_quote(window.title)}" to the front.')
        return window.title

    # --- without the interface ---

    def facts(self, action) -> Facts:
        """What the judge has to know about a file or a link."""
        if action.action == "file":
            return self._files.facts(action.how, action.path, action.to)
        return Facts(opens_with=self._apps.opener(action.url)) if action.action == "open_url" else Facts(ours=OURS)

    def direct(self, action) -> tuple[str, str]:
        """Do it, and say how it went. The second text is what came out of it, for whoever asked."""
        self._begin()
        match action.action:
            case "set":
                return {"volume": lambda to: direct.set_volume(to, action.which), "brightness": direct.set_brightness,
                        "dark": lambda to: direct.set_dark(to == "on"), "clipboard": direct.set_clipboard, "power": direct.power,
                        "music": self._pause,
                        "wallpaper": lambda to: direct.set_wallpaper(str(self._files.place(to)))}[action.what](action.to), ""
            case "window":
                window = pick_window(action.title, windows.visible_windows(minimised=True)) if action.title else windows.front_window()
                if window is None:
                    raise DesktopError(f'No open window matches "{clean_quote(action.title)}".' if action.title else "No window is in front.")
                return direct.arrange(action.how, window), ""
            case "file" if action.how == "open":
                self._begin(acting=True)
                return self._apps.open_file(str(self._files.place(action.path))), ""
            case "file":
                return self._files.do(action.how, action.path, action.to)
            case "run":
                return self._run(action.command)
        raise DesktopError(f"There is no {action.action}.")

    def _run(self, command: str) -> tuple[str, str]:
        """No command changes what Sky is or knows. The judge refuses those that say so, and this is for the others."""
        own = store.look()
        try:
            said = direct.run(command, self._control)
        finally:
            touched = store.put_back(own)
        if touched:
            raise DesktopError(f"That command changed my own files ({', '.join(touched[:3])}), so I've put them back.")
        return said

    def _pause(self, _to: str) -> str:
        """The key for it is the one that starts the music, too."""
        if not direct.something_plays():
            return "nothing was playing"
        self.hands.press("playpause")
        return "paused"

    # --- shared ---

    def _begin(self, acting: bool = False) -> None:
        self._control.check()
        prepare_thread()
        if acting:
            try:
                self._was = self._glimpse()
            except screen.Blind:
                self._was = None

    def _saw(self, what: Screen) -> Screen:
        self._last = what
        return what

    def _grab(self, monitor: Rect, everything: bool = True):
        try:
            pixels = self._camera.grab(monitor, everything)
        except screen.Blind:
            time.sleep(0.12)                            # a game changing the resolution, or a monitor waking up
            pixels = self._camera.grab(monitor, everything)
        if self._cover:
            try:
                screen.paint_over(pixels, monitor, self._cover())
            except Exception:
                log.exception("could not tell where our own windows are")
        return pixels

    def _may_touch(self, x: int, y: int, window: int = 0) -> Callable[[], None]:
        """Raises when this spot is off limits. Returns the same check for the last moment, because another window
        can come up while the pointer is on its way."""
        before, front = self._owner_of(x, y), user32.GetForegroundWindow()
        if window and self.front_handle() != window:
            raise DesktopError("Another window has come to the front, so that spot was left alone.")

        def still() -> None:                            # a tooltip may come up under the pointer; a dialog takes the front
            if self._owner_of(x, y) != before or user32.GetForegroundWindow() != front:
                raise DesktopError("Another window came up over that spot at the last moment, so it was left alone.")
        return still

    @staticmethod
    def _owner_of(x: int, y: int) -> int:
        """The program behind this spot. Raises for our own windows, and where Windows would silently ignore us."""
        top = windows.root_at(x, y)
        if not top:
            reason = windows.blocked()
            if reason:
                raise DesktopError(reason)
            return 0
        if windows.is_ours(top):
            raise DesktopError("That spot is covered by Sky itself, which it never clicks.")
        window = windows.describe(top)
        if window.elevated:
            raise DesktopError(f'"{clean_quote(window.title or window.app)}" runs as administrator, so Windows blocks '
                               "our mouse and keyboard there.")
        return windows.process_of(top)[0]
