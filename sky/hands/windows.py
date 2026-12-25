"""What is on the desktop: monitors, windows, who owns them, which one is in front, and how to bring one there."""
from __future__ import annotations

import ctypes
import os
import re
import time
import unicodedata
from typing import NamedTuple

from ..contracts import Rect, Window
from .win32 import (DWORD, GUITHREADINFO, HANDLE, INPUT, INT, LASTINPUTINFO, MARK, MONITORENUMPROC, MONITORINFO, POINT, PROCESSENTRY32W, RECT,
                    WNDENUMPROC, advapi32, dwmapi, kernel32, shell32, user32)

DESKTOP = ("Progman", "WorkerW")
TASKBAR = ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")
TIPS = ("tooltips_class32", "SysShadow", "Xaml_Tooltip")
MENU = "#32768"
SHELL_PROGRAMS = {"explorer.exe", "searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe",
                  "shellexperiencehost.exe", "shellhost.exe", "textinputhost.exe", "lockapp.exe"}
APP_FRAME, CORE = "ApplicationFrameWindow", "Windows.UI.Core.CoreWindow"    # Store apps: a frame, and the app in it

STYLE, EXSTYLE = -16, -20
CAPTION, THICKFRAME = 0x00C00000, 0x00040000
TOPMOST, CLICK_THROUGH, TOOL, IN_TASKBAR, LAYERED, NO_ACTIVATE = 0x8, 0x20, 0x80, 0x40000, 0x80000, 0x08000000

ADMIN_PROMPT = "Windows is asking for administrator permission, and only you can answer that."
LOCKED = "The PC is locked."
HIDDEN = "Windows isn't letting programs see the screen right now."


# --- text ---------------------------------------------------------------------------------------------

def clean(text: str | None, limit: int = 100) -> str:
    """One readable line: no line breaks, control characters, zero-width characters or icon-font glyphs."""
    if not text:
        return ""
    text = "".join(" " if c.isspace() else c for c in text[:limit * 20]
                   if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs", "Cn"))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


# --- start-up -----------------------------------------------------------------------------------------

def make_dpi_aware() -> None:
    """Work in real pixels on every monitor. Harmless when something else already saw to it."""
    try:
        user32.SetProcessDpiAwarenessContext(-4)        # per monitor, version 2; Windows 10 1703 and newer
    except (AttributeError, OSError):
        pass


# --- monitors and the pointer -------------------------------------------------------------------------

def _rect(r: RECT) -> Rect:
    return Rect(r.left, r.top, r.right, r.bottom)


def monitors() -> list[Rect]:
    """Every monitor, the main one first, then left to right."""
    found: list[Rect] = []

    @MONITORENUMPROC
    def each(_monitor, _dc, rect, _):
        found.append(_rect(rect.contents))
        return True

    user32.EnumDisplayMonitors(None, None, each, 0)
    return sorted(found, key=lambda r: ((r.left, r.top) != (0, 0), r.left, r.top))


def _monitor_rect(monitor) -> Rect:
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return _rect(info.rcMonitor)
    return next(iter(monitors()), Rect(0, 0, 0, 0))


def monitor_handles() -> list[int]:
    found: list[int] = []

    @MONITORENUMPROC
    def each(monitor, _dc, _rect, _):
        found.append(monitor)
        return True

    user32.EnumDisplayMonitors(None, None, each, 0)
    return found


def work_areas() -> list[Rect]:
    """Every monitor without its taskbar, from left to right."""
    found = []
    for monitor in monitor_handles():
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            found.append(_rect(info.rcWork))
    return sorted(found)


def monitor_of(handle: int) -> Rect:
    """The monitor that shows most of this window."""
    return _monitor_rect(user32.MonitorFromWindow(handle, 2))       # 2 = or else the nearest one


def monitor_for(window: Window) -> Rect:
    """The monitor to look at for this window. The desktop is behind all of them; its icons are on the main one."""
    return next(iter(monitors()), Rect(0, 0, 0, 0)) if window.kind in DESKTOP else monitor_of(window.handle)


def monitor_at(x: int, y: int) -> Rect:
    return _monitor_rect(user32.MonitorFromPoint(POINT(x, y), 2))


def pointer() -> tuple[int, int] | None:
    """Where the mouse pointer is, or None while Windows won't say (admin prompt, lock screen)."""
    p = POINT()
    return (p.x, p.y) if user32.GetCursorPos(ctypes.byref(p)) else None


def idle_for() -> float:
    """Seconds since somebody last used the mouse or the keyboard."""
    last = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
    return ((kernel32.GetTickCount() - last.dwTime) & 0xFFFFFFFF) / 1000 if user32.GetLastInputInfo(ctypes.byref(last)) else 0.0


def lets_pointer(x: int, y: int) -> bool:
    """Whether the pointer may go there. Games like to keep it inside their window."""
    r = RECT()
    return not user32.GetClipCursor(ctypes.byref(r)) or r.left <= x < r.right and r.top <= y < r.bottom


_last_pointer = (0, 0)


def cursor() -> tuple[int, int]:
    """Where the mouse pointer is; the last known place while Windows won't say."""
    global _last_pointer
    _last_pointer = pointer() or _last_pointer
    return _last_pointer


# --- programs -----------------------------------------------------------------------------------------

def process_of(handle: int) -> tuple[int, int]:
    """(process id, thread id) behind a window; zeros when it's gone."""
    pid = DWORD()
    thread = user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return pid.value, thread


def is_ours(handle: int) -> bool:
    return process_of(handle)[0] == os.getpid()


def _programs() -> dict[int, str]:
    """Every running program by process id. Works for those we may not open, too."""
    names: dict[int, str] = {}
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)              # 2 = processes
    if not snapshot or snapshot == HANDLE(-1).value:
        return names
    entry = PROCESSENTRY32W(dwSize=ctypes.sizeof(PROCESSENTRY32W))
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        names[entry.th32ProcessID] = entry.szExeFile.lower()
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return names


def _is_elevated(process) -> bool:
    """Whether an open process runs as administrator. When Windows won't tell us, it does."""
    token = HANDLE()
    if not advapi32.OpenProcessToken(process, 8, ctypes.byref(token)):      # 8 = query
        return True
    try:
        value, size = INT(), DWORD()
        ok = advapi32.GetTokenInformation(token, 20, ctypes.byref(value), 4, ctypes.byref(size))    # 20 = elevation
        return bool(not ok or value.value)
    finally:
        kernel32.CloseHandle(token)


_we_are_elevated: bool | None = None


def program_of(pid: int) -> str:
    """File name of a running program, in lower case, or ""."""
    return _look_up(pid)[0] if pid else ""


def _look_up(pid: int) -> tuple[str, bool]:
    """(file name in lower case, whether it is out of our reach because it runs as administrator)."""
    global _we_are_elevated
    if _we_are_elevated is None:
        _we_are_elevated = _is_elevated(kernel32.GetCurrentProcess())
    process = kernel32.OpenProcess(0x1000, False, pid)                      # 0x1000 = query, limited
    if not process:
        denied = ctypes.get_last_error() == 5
        return _programs().get(pid, ""), denied and not _we_are_elevated
    try:
        path = _path(process)
        name = os.path.basename(path.replace("\\", "/")).lower() if path else _programs().get(pid, "")
        return name, not _we_are_elevated and _is_elevated(process)
    finally:
        kernel32.CloseHandle(process)


def _path(process) -> str:
    size = DWORD(1024)
    path = ctypes.create_unicode_buffer(size.value)
    return path.value if kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)) else ""


# --- windows ------------------------------------------------------------------------------------------

def _kind(handle: int) -> str:
    text = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(handle, text, 256)
    return text.value


def _title(handle: int) -> str:
    text = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(handle, text, 512)        # for other programs Windows answers itself, so this can't hang
    return clean(text.value, 200)


def rect_of(handle: int) -> Rect:
    """The visible frame of a window, without the invisible border Windows adds for resizing."""
    r = RECT()
    if dwmapi.DwmGetWindowAttribute(handle, 9, ctypes.byref(r), 16) != 0 or r.right <= r.left:
        user32.GetWindowRect(handle, ctypes.byref(r))
    return _rect(r)


def _is_cloaked(handle: int) -> bool:
    """Hidden by Windows although it says it's visible: asleep, or on another virtual desktop."""
    value = DWORD()
    return dwmapi.DwmGetWindowAttribute(handle, 14, ctypes.byref(value), 4) == 0 and value.value != 0


def _is_shown(handle: int, minimised: bool = False) -> bool:
    if not user32.IsWindowVisible(handle) or _is_cloaked(handle):
        return False
    if user32.IsIconic(handle):
        return minimised
    if user32.GetWindowLongPtrW(handle, EXSTYLE) & LAYERED:
        alpha, flags = ctypes.c_uint8(255), DWORD()
        if (user32.GetLayeredWindowAttributes(handle, None, ctypes.byref(alpha), ctypes.byref(flags))
                and flags.value & 2 and alpha.value == 0):
            return False                            # painted with zero opacity
    rect = rect_of(handle)
    return rect.width > 0 and rect.height > 0 and rect.overlap(monitor_of(handle)) is not None


def _is_main(handle: int, minimised: bool = False) -> bool:
    """Whether this is something a person would call a window, not an overlay, tool tip or helper."""
    style = user32.GetWindowLongPtrW(handle, EXSTYLE)
    if style & CLICK_THROUGH or (style & (TOOL | NO_ACTIVATE) and not style & IN_TASKBAR):
        return False
    return (_kind(handle) not in DESKTOP + TASKBAR + TIPS + (CORE,) and not is_ours(handle)     # CORE: Start, search
            and _is_shown(handle, minimised))


def _top_level() -> list[int]:
    """Handles of all top-level windows, front to back."""
    found: list[int] = []

    @WNDENUMPROC
    def each(handle, _):
        found.append(handle or 0)
        return True

    user32.EnumWindows(each, 0)
    return found


def describe(handle: int) -> Window:
    kind = _kind(handle)
    pid = process_of(handle)[0]
    if kind == APP_FRAME:                           # say which Store app is in the frame
        core = user32.FindWindowExW(handle, None, CORE, None)
        pid = process_of(core)[0] if core else pid
    app, elevated = _look_up(pid)
    title = "Desktop" if kind in DESKTOP else "Taskbar" if kind in TASKBAR else _title(handle)
    return Window(handle, title, app, rect_of(handle), kind, elevated)


def visible_windows(minimised: bool = False) -> list[Window]:
    """Every window a person would name, front to back. Never one of ours."""
    found = [describe(handle) for handle in _top_level() if _is_main(handle, minimised)]
    return [window for window in found if window.title]


def front_window() -> Window | None:
    """The window in front. When that is one of ours, the one right behind it."""
    handle = user32.GetForegroundWindow()
    if handle:
        handle = user32.GetAncestor(handle, 2) or handle        # 2 = its top-level window
        if not is_ours(handle) and _kind(handle) not in TIPS and _is_shown(handle):
            return describe(_with_icons(handle))
    behind = next(iter(visible_windows()), None)
    if behind:
        return behind
    handle = user32.GetShellWindow()
    return describe(_with_icons(handle)) if handle and not is_ours(handle) else None


def has_keyboard(handle: int) -> bool:
    """Whether keys go to this window, the way front_window() would name it."""
    active = user32.GetForegroundWindow()
    return bool(active) and _with_icons(user32.GetAncestor(active, 2) or active) == handle


def _with_icons(handle: int) -> int:
    """The desktop is made of several windows. This is the one with the icons in it; any other window is itself."""
    if _kind(handle) not in DESKTOP:
        return handle
    return next((h for h in _top_level() if _kind(h) in DESKTOP
                 and user32.FindWindowExW(h, None, "SHELLDLL_DefView", None)), handle)


def popups_of(window: Window) -> list[Window]:
    """Open menus, dropdowns and the like that belong to this window and lie on top of it, topmost first."""
    core = user32.FindWindowExW(window.handle, None, CORE, None) if window.kind == APP_FRAME else None
    owners = [process_of(h) for h in (window.handle, core) if h]
    programs, threads = {pid for pid, _ in owners}, {thread for _, thread in owners}
    found = []
    for handle in _top_level():
        if handle == window.handle or len(found) == 6:
            break
        pid, thread = process_of(handle)
        if pid not in programs or pid == os.getpid() or user32.GetWindowLongPtrW(handle, EXSTYLE) & CLICK_THROUGH:
            continue
        kind = _kind(handle)
        if kind in DESKTOP + TASKBAR + TIPS or not _is_shown(handle):
            continue
        owner = user32.GetWindow(handle, 4)                     # 4 = owner
        for _ in range(4):
            if not owner or owner == window.handle:
                break
            owner = user32.GetWindow(owner, 4)
        framed = user32.GetWindowLongPtrW(handle, STYLE) & CAPTION == CAPTION
        if kind == MENU or owner == window.handle or (thread in threads and not framed):
            found.append(describe(handle))
    return found


def root_at(x: int, y: int) -> int:
    """The top-level window a click here would reach. Looks through click-through overlays, as a click does."""
    handle = user32.WindowFromPoint(POINT(x, y))
    return (user32.GetAncestor(handle, 2) or handle) if handle else 0


def largest_rest(rect: Rect, cover: Rect) -> Rect | None:
    """The biggest part of rect that cover leaves free."""
    if rect.overlap(cover) is None:
        return rect
    strips = (Rect(rect.left, rect.top, cover.left, rect.bottom), Rect(cover.right, rect.top, rect.right, rect.bottom),
              Rect(rect.left, rect.top, rect.right, cover.top), Rect(rect.left, cover.bottom, rect.right, rect.bottom))
    best = max(strips, key=lambda s: max(s.width, 0) * max(s.height, 0))
    return best if best.width > 0 and best.height > 0 else None


def showing(rect: Rect, handle: int) -> Rect | None:
    """The part of rect where this window really is on top, or None when something else covers it."""
    desktop = _kind(handle) in DESKTOP
    for _ in range(3):
        top = root_at(*rect.center)
        if not top or top == handle or is_ours(top) or (desktop and _kind(top) in DESKTOP):
            return rect
        rest = largest_rest(rect, rect_of(top))
        if rest is None or rest == rect or rest.width < 6 or rest.height < 6:
            return None
        rect = rest
    return None


# --- bringing a window to the front -------------------------------------------------------------------

def _until(done, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not done():
        if time.monotonic() > end:
            return False
        time.sleep(0.015)
    return True


def _in_front(handle: int) -> bool:
    front = user32.GetForegroundWindow()
    return bool(front) and (front == handle or user32.GetAncestor(front, 3) == user32.GetAncestor(handle, 3))


def earn_focus() -> None:
    """Windows only lets the program that made the last input change the front window. So move the mouse by nothing."""
    nudge = INPUT(type=0)
    nudge.mi.dwFlags, nudge.mi.dwExtraInfo = 1, MARK
    user32.SendInput(1, ctypes.byref(nudge), ctypes.sizeof(INPUT))
    user32.AllowSetForegroundWindow(0xFFFFFFFF)     # and let whatever we start next do the same


def _attached(handle: int) -> None:
    """Ask again while sharing input with the program in front, so Windows counts us as part of it."""
    front = user32.GetForegroundWindow()
    if not front or user32.IsHungAppWindow(front):
        return
    theirs, mine = process_of(front)[1], kernel32.GetCurrentThreadId()
    if theirs and theirs != mine and user32.AttachThreadInput(mine, theirs, True):
        try:
            user32.BringWindowToTop(handle)
            user32.SetForegroundWindow(handle)
        finally:
            user32.AttachThreadInput(mine, theirs, False)


def _with_alt(handle: int) -> None:
    """Holding Alt lifts the lock. The unused key in between keeps Alt from opening a menu."""
    def tap(key: int, flags: int) -> None:
        event = INPUT(type=1)
        event.ki.wVk, event.ki.dwFlags, event.ki.dwExtraInfo = key, flags, MARK
        user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))
    tap(0x12, 0)
    try:
        tap(0xE8, 0)
        tap(0xE8, 2)
        user32.SetForegroundWindow(handle)
    finally:
        tap(0x12, 2)


class Box(NamedTuple):
    """A plain Windows edit box that has the cursor. It takes text as a message, which can't get mixed up."""
    handle: int
    lines: bool         # more than one
    locked: bool
    secret: bool
    digits: bool        # only takes digits, so those have to be typed


_EDITS = re.compile(r"(windowsforms10\.)?(edit|richedit\w*)(\..*)?|tedit|tmemo|trichedit", re.I)
_SLOW = re.compile(r"windows\.ui\.|microsoft\.ui\.|inputsite|applicationframe|winui|xaml", re.I)
_TOLD_TO = {"replace": 0xC2, "select": 0xB1, "length": 0x0E, "show": 0xB7}


def _with_cursor(window: int) -> int:
    """The control inside a window that gets the keys, or 0."""
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    return (info.hwndFocus or 0) if user32.GetGUIThreadInfo(process_of(window)[1], ctypes.byref(info)) else 0


def edit_box(window: int) -> Box | None:
    """The edit box that has the cursor, if it is one of Windows' own. Notepad has one, a browser doesn't."""
    handle = _with_cursor(window)
    if not handle or not _EDITS.fullmatch(_kind(handle)):
        return None
    style = user32.GetWindowLongPtrW(handle, -16)
    return Box(handle, bool(style & 0x4), bool(style & 0x800), bool(style & 0x20), bool(style & 0x2000))


def reads_slowly(window: int) -> bool:
    """Whether this is one of Windows' newer programs, which mix up letters that come too fast."""
    return any(_SLOW.search(_kind(handle)) for handle in (window, _with_cursor(window)) if handle)


def tell_box(box: Box, what: str, first: int = 0, text: str | int = 0) -> int | None:
    """Send an edit box a message and wait until it is done with it. None when it didn't get it."""
    said = ctypes.create_unicode_buffer(text) if isinstance(text, str) else None
    answer = ctypes.c_size_t()
    done = user32.SendMessageTimeoutW(box.handle, _TOLD_TO[what], first, ctypes.addressof(said) if said else text, 2, 3000,
                                      ctypes.byref(answer))
    return answer.value if done else None


def keeps_up(handle: int, milliseconds: int = 50) -> bool:
    """Whether a program is taking in what it gets right now, or still busy with something."""
    return bool(user32.SendMessageTimeoutW(handle, 0, 0, 0, 2, milliseconds, None))      # nothing, unless it hangs


def focus(handle: int) -> bool:
    """Bring a window to the front, opening it up if it was minimised. True when it really got there."""
    if not handle or not user32.IsWindow(handle) or user32.IsHungAppWindow(handle):
        return False
    if user32.IsIconic(handle):
        user32.ShowWindowAsync(handle, 9)           # 9 = restore
        _until(lambda: not user32.IsIconic(handle), 1.0)
    popup = user32.GetLastActivePopup(handle)       # a dialog that has to be answered first
    target = popup if popup and user32.IsWindowVisible(popup) else handle
    if _in_front(target):
        return True
    earn_focus()
    user32.SetForegroundWindow(target)
    if _until(lambda: _in_front(target), 0.25):
        return True
    for insist in (_attached, _with_alt):
        insist(target)
        if _until(lambda: _in_front(target), 0.25):
            return True
    return False


# --- games, videos and closed doors -------------------------------------------------------------------

def _fills_monitor(handle: int) -> bool:
    if not _is_shown(handle) or _kind(handle) in DESKTOP + TASKBAR + TIPS:
        return False
    rect, screen = rect_of(handle), monitor_of(handle)
    if rect.overlap(screen) != screen or user32.GetWindowLongPtrW(handle, EXSTYLE) & CLICK_THROUGH:
        return False
    if _look_up(process_of(handle)[0])[0] in SHELL_PROGRAMS:
        return False                                # Alt+Tab, Start and the like cover the screen for a moment too
    if _kind(handle) == APP_FRAME:                  # Store apps keep their frame style, even full screen
        return not user32.IsZoomed(handle)
    style = user32.GetWindowLongPtrW(handle, STYLE)
    return style & CAPTION != CAPTION and not style & THICKFRAME


def full_screen_app(on: Rect | None = None) -> bool:
    """Whether a game or video covers a whole monitor. Maximised windows and the desktop don't count.

    Looks at the window in front, wherever it is; with `on`, at the topmost window on that monitor instead.
    """
    if on is not None:
        for handle in _top_level():
            style = user32.GetWindowLongPtrW(handle, EXSTYLE)
            if style & CLICK_THROUGH or is_ours(handle) or not _is_shown(handle) or _kind(handle) in TASKBAR + TIPS:
                continue
            if monitor_of(handle) == on and not style & (TOOL | NO_ACTIVATE):
                return _fills_monitor(handle)
        return False
    state = INT()
    if shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value == 3:
        return True                                 # 3 = Direct3D has the screen to itself
    handle = user32.GetForegroundWindow()
    if handle and is_ours(handle):
        handle = next((h for h in _top_level() if _is_main(h)), None)
    return bool(handle) and _fills_monitor(handle)


def playing() -> bool:
    """Whether the user is in a game: something covers a whole monitor, or the program in front is one that Windows takes for a game,
    in a window or not. Its Game Mode goes by the same list."""
    if full_screen_app():
        return True
    handle = user32.GetForegroundWindow()
    if handle and is_ours(handle):
        handle = next((h for h in _top_level() if _is_main(h)), None)
    process = kernel32.OpenProcess(0x1000, False, process_of(handle)[0]) if handle else None
    if not process:
        return False
    try:
        return _path(process).casefold() in _games()
    finally:
        kernel32.CloseHandle(process)


_known_games: tuple[float, frozenset[str]] = (-1e9, frozenset())


def _games() -> frozenset[str]:
    """The programs Windows takes for games, at most a minute old."""
    global _known_games
    if time.monotonic() - _known_games[0] > 60:
        import winreg
        found = set()
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"System\GameConfigStore\Children") as games:
                for n in range(winreg.QueryInfoKey(games)[0]):
                    try:
                        with winreg.OpenKey(games, winreg.EnumKey(games, n)) as game:
                            found.add(str(winreg.QueryValueEx(game, "MatchedExeFullPath")[0]).casefold())
                    except OSError:
                        pass                    # one without a path, or it has just gone
        except OSError:
            pass
        _known_games = time.monotonic(), frozenset(found)
    return _known_games[1]


def _desktop_name(desktop) -> str:
    name, size = ctypes.create_unicode_buffer(128), DWORD()
    ok = user32.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(size))    # 2 = name
    return name.value.lower() if ok else ""


def blocked() -> str:
    """Why no program may look or act right now, as a sentence, or "" when everything is fine."""
    desktop = user32.OpenInputDesktop(0, False, 1)              # fails while the admin prompt or lock screen is up
    if desktop:
        try:
            same = _desktop_name(desktop) == _desktop_name(user32.GetThreadDesktop(kernel32.GetCurrentThreadId()))
        finally:
            user32.CloseDesktop(desktop)
        if same:
            front = user32.GetForegroundWindow()
            app = _look_up(process_of(front)[0])[0] if front and not is_ours(front) else ""
            return {"consent.exe": ADMIN_PROMPT, "lockapp.exe": LOCKED, "logonui.exe": LOCKED}.get(app, "")
    running = set(_programs().values())
    return ADMIN_PROMPT if "consent.exe" in running else LOCKED if "logonui.exe" in running else HIDDEN
