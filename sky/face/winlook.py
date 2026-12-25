"""The few things about our own windows that Qt can't do by itself. All of them do nothing elsewhere."""
from __future__ import annotations

import ctypes
import sys

WINDOWS = sys.platform == "win32"
_EX_STYLE, _TOPMOST, _TRANSPARENT, _LAYERED, _NO_ACTIVATE = -20, 0x8, 0x20, 0x80000, 0x08000000


class _Rect(ctypes.Structure):
    _fields_ = [(n, ctypes.c_long) for n in ("left", "top", "right", "bottom")]


class _Thread(ctypes.Structure):        # GUITHREADINFO
    _fields_ = [("size", ctypes.c_uint32), ("flags", ctypes.c_uint32), *((n, ctypes.c_void_p) for n in "abcdef"), ("caret", _Rect)]


if WINDOWS:
    _user = ctypes.WinDLL("user32", use_last_error=True)
    _user.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _user.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    _user.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _user.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
    _user.GetWindow.argtypes, _user.GetWindow.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
    _user.IsWindowVisible.argtypes = [ctypes.c_void_p]
    _user.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
    _user.GetGUIThreadInfo.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Thread)]
    _dwm = ctypes.WinDLL("dwmapi")
    _dwm.DwmGetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]


def light_taskbar() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "SystemUsesLightTheme")[0])
    except (ImportError, OSError):
        return False


def hide_from_capture(widget, on: bool = True) -> bool:
    """Keep a window out of every screenshot and recording. True if Windows agreed (10 2004 and later)."""
    return WINDOWS and bool(_user.SetWindowDisplayAffinity(int(widget.winId()), 0x11 if on else 0))


def _style(widget, bits: int, on: bool) -> None:
    if WINDOWS:
        handle = int(widget.winId())
        old = _user.GetWindowLongPtrW(handle, _EX_STYLE)
        new = old | bits if on else old & ~bits
        if new != old:
            _user.SetWindowLongPtrW(handle, _EX_STYLE, new)


def click_through(widget, on: bool) -> None:
    """Let clicks fall through to whatever is below. Needed while the agent works the mouse."""
    _style(widget, _TRANSPARENT | (_LAYERED if on else 0), on)


def never_activate(widget, on: bool) -> None:
    """Clicking the window doesn't take the keyboard away from the program in front."""
    _style(widget, _NO_ACTIVATE, on)


class _Power(ctypes.Structure):         # SYSTEM_POWER_STATUS
    _fields_ = [("plugged_in", ctypes.c_uint8), ("flags", ctypes.c_uint8), ("percent", ctypes.c_uint8), ("saver", ctypes.c_uint8), ("left", ctypes.c_uint32), ("full", ctypes.c_uint32)]


def on_battery() -> bool:
    power = _Power(1)
    return WINDOWS and bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power))) and power.plugged_in == 0


def likes_motion() -> bool:
    """Whether Windows is set to show animations. Some people get dizzy from them."""
    on = ctypes.c_int(1)
    return not WINDOWS or not _user.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0) or bool(on.value)


def mouse_down() -> bool:
    """Whether a mouse button is down, or was since the last time somebody asked. Anywhere on the screen."""
    return WINDOWS and any(_user.GetAsyncKeyState(button) & 0x8001 for button in (1, 2, 4))


def escape_down() -> bool:
    return WINDOWS and bool(_user.GetAsyncKeyState(0x1B) & 0x8001)


def _menu_open() -> bool:
    """Whether the program in front has a menu open."""
    info = _Thread(size=ctypes.sizeof(_Thread))
    return bool(_user.GetGUIThreadInfo(0, ctypes.byref(info)) and info.flags & 0x1C)


def _covers(handle: int, ours: _Rect, wide: int) -> bool:
    """Whether this window lies over us and is at least so wide."""
    r, hidden = _Rect(), ctypes.c_uint32()
    if not _user.IsWindowVisible(handle) or not _user.GetWindowRect(handle, ctypes.byref(r)):
        return False
    if _dwm.DwmGetWindowAttribute(handle, 14, ctypes.byref(hidden), 4) == 0 and hidden.value:      # 14 = cloaked: there, but not on the screen
        return False
    overlap = r.left < ours.right and r.right > ours.left and r.top < ours.bottom and r.bottom > ours.top
    return overlap and r.right - r.left >= wide


def keep_on_top(widget, over_everything: bool = False) -> bool:
    """Some programs push themselves above "always on top" windows; climb back up. Menus, tooltips and the like are narrow and
    belong in front of us, unless we are one ourselves."""
    if not WINDOWS:
        return False
    handle, ours = int(widget.winId()), _Rect()
    _user.GetWindowRect(handle, ctypes.byref(ours))
    above, buried = handle, not _user.GetWindowLongPtrW(handle, _EX_STYLE) & _TOPMOST
    for _ in range(200):                    # windows come and go while we look
        above = _user.GetWindow(above, 3)       # 3 = the next one up
        if not above or buried:
            break
        buried = _covers(above, ours, 1 if over_everything else round(1.4 * (ours.right - ours.left)))
    if buried and (over_everything or not _menu_open()):
        _user.SetWindowPos(handle, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x13)    # no size, move, activate
        return True
    return False
