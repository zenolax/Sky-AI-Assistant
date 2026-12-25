"""What Windows does without anybody clicking: volume, brightness, dark mode, the clipboard, windows, and commands."""
from __future__ import annotations

import ctypes
import logging
import os
import re
import subprocess
import threading
import time
from ctypes import wintypes

from ..contracts import DesktopError, Rect, Window
from ..control import Control
from . import clipboard, windows
from .win32 import prepare_com

log = logging.getLogger("sky.hands")

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PATIENCE = 60.0             # seconds a command may take
MOST_OUTPUT = 8000          # characters of what it says


# --- sound --------------------------------------------------------------------------------------------
# Core Audio has no friendly face for Python, so its methods are called by their place in the interface.

def guid(text: str):
    found = (ctypes.c_byte * 16)()
    ctypes.WinDLL("ole32").CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(found))
    return found


class Com:
    """A COM pointer whose methods are called by number. Lets go of it by itself."""

    def __init__(self, pointer: int | None) -> None:
        if not pointer:
            raise DesktopError("Windows has no sound device right now.")
        self._pointer = pointer

    def call(self, number: int, *arguments, types=(), fine=(0,)) -> int:
        table = ctypes.cast(self._pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        method = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[number])
        result = method(self._pointer, *arguments)
        if result not in fine:
            if result & 0xFFFFFFFF == 0x80070490:       # not found
                raise DesktopError("Windows has no speakers or headphones right now.")
            raise DesktopError(f"Windows wouldn't do that with the sound (error {result & 0xFFFFFFFF:08X}).")
        return result

    def get(self, number: int, *arguments, types=(), kind=ctypes.c_void_p):
        """Call a method that hands something back through its last argument."""
        found = kind()
        self.call(number, *arguments, ctypes.byref(found), types=(*types, ctypes.c_void_p), fine=range(2**31))
        return found.value

    def also(self, interface: str) -> "Com":
        return Com(self.get(0, guid(interface), types=(ctypes.c_void_p,)))

    def __del__(self) -> None:
        try:
            self.call(2, fine=range(-2**31, 2**31))
        except Exception:
            pass


def _devices() -> Com:
    prepare_com()
    found, all_ways = ctypes.c_void_p(), 0x17
    ctypes.WinDLL("ole32").CoCreateInstance(guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), None, all_ways,
                                            guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}"), ctypes.byref(found))
    return Com(found.value)


def speakers() -> Com:
    return Com(_devices().get(4, 0, 1, types=(ctypes.c_int, ctypes.c_int)))         # the default one, for playing, for media


def part_of(device: Com, interface: str) -> Com:
    return Com(device.get(3, guid(interface), 0x17, None, types=(ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p)))


def _sessions(device: Com) -> list[Com]:
    """What programs have to do with this device. Each program has its own."""
    every = Com(part_of(device, "{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}").get(5))
    return [Com(every.get(4, n, types=(ctypes.c_int,))) for n in range(every.get(3, kind=ctypes.c_int))]


def something_plays() -> bool:
    """Whether any program has a sound going, on any speakers. One that is quiet for a moment counts, and so does not knowing."""
    try:
        found = Com(_devices().get(3, 0, 1, types=(ctypes.c_int, wintypes.DWORD)))     # all for playing that are plugged in
        for n in range(found.get(3, kind=wintypes.UINT)):
            device = Com(found.get(4, n, types=(wintypes.UINT,)))
            if any(session.get(3, kind=ctypes.c_int) == 1 for session in _sessions(device)):
                return True
        return False
    except (DesktopError, OSError):
        return True


def set_volume(to: str, which: str = "") -> str:
    """The volume of the PC, or of one program. Says what it is now."""
    device = speakers()
    if not which:
        master = part_of(device, "{5CDF2C82-841E-4546-9722-0CF74078229A}")
        # number of: set level, get level, set mute, get mute
        return "the volume is " + _turn([master], to, 7, 9, 14, 15)
    mine, playing = [], []
    for session in _sessions(device):
        name = windows.program_of(session.also("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}").get(14, kind=wintypes.DWORD) or 0)
        if name:
            playing.append(name.removesuffix(".exe"))
            if fits(which, name):
                mine.append(session.also("{87CE5498-68D6-44E5-9215-6DA47EF883D8}"))
    if not mine:
        raise DesktopError(f'"{which}" isn\'t playing anything, so it has no volume of its own right now.'
                           + (f" These are: {', '.join(dict.fromkeys(playing))}." if playing else ""))
    return f"{which} is " + _turn(mine, to, 3, 4, 5, 6)


def fits(said: str, program: str) -> bool:
    """Whether somebody may mean this program: "Google Chrome" is chrome.exe."""
    name = re.sub(r"[^a-z0-9]", "", program.lower().removesuffix(".exe"))
    words = re.findall(r"[a-z0-9]+", said.lower())
    return bool(name) and ("".join(words) == name or name in words or len(name) > 3 and name in "".join(words)
                           or any(len(word) > 3 and word in name for word in words))


def _turn(volumes: list[Com], to: str, set_level: int, get_level: int, set_mute: int, get_mute: int) -> str:
    level = 0.0
    for volume in volumes:
        level = volume.get(get_level, kind=ctypes.c_float)
        if to in ("mute", "unmute"):
            volume.call(set_mute, to == "mute", None, types=(ctypes.c_int, ctypes.c_void_p), fine=(0, 1))
            continue
        level = aim(level * 100, to) / 100
        volume.call(set_level, level, None, types=(ctypes.c_float, ctypes.c_void_p))
        if level > 0 and volume.get(get_mute, kind=ctypes.c_int):
            volume.call(set_mute, 0, None, types=(ctypes.c_int, ctypes.c_void_p), fine=(0, 1))
    return "muted now" if to == "mute" else f"{level * 100:.0f}% now"


def aim(now: float, to: str) -> int:
    """30 is 30, +10 is ten more than now, and it stays between 0 and 100."""
    return round(min(max(now + int(to) if to[0] in "+-" else int(to), 0), 100))


# --- light --------------------------------------------------------------------------------------------

class _Screen(ctypes.Structure):
    _fields_ = [("handle", ctypes.c_void_p), ("name", ctypes.c_wchar * 128)]


def set_brightness(to: str) -> str:
    """Of every monitor that listens. Laptops do it their own way."""
    dxva2, done = ctypes.WinDLL("dxva2"), []
    for monitor in windows.monitor_handles():
        count = wintypes.DWORD()
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(ctypes.c_void_p(monitor), ctypes.byref(count)) or not count.value:
            continue
        screens = (_Screen * count.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(ctypes.c_void_p(monitor), count, screens):
            continue
        for screen in screens:
            handle, low, now, high = ctypes.c_void_p(screen.handle), wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
            if dxva2.GetMonitorBrightness(handle, ctypes.byref(low), ctypes.byref(now), ctypes.byref(high)) and high.value > low.value:
                room = high.value - low.value
                level = aim((now.value - low.value) * 100 / room, to)
                if dxva2.SetMonitorBrightness(handle, wintypes.DWORD(low.value + round(room * level / 100))):
                    done.append(level)
        dxva2.DestroyPhysicalMonitors(count, screens)
    if not done:
        done = _laptop_brightness(to)
    if not done:
        raise DesktopError("None of your monitors lets Windows change its brightness. It has buttons for that.")
    return f"the brightness is {done[0]}% now" + (f" on {len(done)} monitors" if len(done) > 1 else "")


def _laptop_brightness(to: str) -> list[int]:
    try:
        prepare_com()
        import comtypes.client
        wmi, done = comtypes.client.CoGetObject(r"winmgmts:\\.\root\wmi", dynamic=True), []
        now = [int(m.CurrentBrightness) for m in wmi.InstancesOf("WmiMonitorBrightness")]
        for n, method in enumerate(wmi.InstancesOf("WmiMonitorBrightnessMethods")):
            level = aim(now[n] if n < len(now) else 50, to)
            method.WmiSetBrightness(1, level)
            done.append(level)
        return done
    except Exception as error:          # most PCs have no such thing
        log.info("no laptop screen: %s", type(error).__name__)
        return []


def set_dark(on: bool) -> str:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(not on))
    tell = ctypes.WinDLL("user32").SendMessageTimeoutW
    tell.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
    tell(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 2, 200, None)          # every window: the settings have changed
    return f"{'dark' if on else 'light'} mode is on"


def set_wallpaper(path: str) -> str:
    if not os.path.isfile(path) or not path.lower().endswith((".jpg", ".jpeg", ".png", ".bmp", ".webp", ".heic", ".tif", ".tiff", ".gif")):
        raise DesktopError(f"There is no picture at {path}.")
    if not ctypes.WinDLL("user32").SystemParametersInfoW(20, 0, ctypes.c_wchar_p(path), 3):         # keep it, and tell everybody
        raise DesktopError("Windows wouldn't take that picture as the wallpaper.")
    return "that picture is the wallpaper now, unless a program for live wallpapers paints over it"


def set_clipboard(text: str) -> str:
    clipboard.set_text(text)
    return "it is on the clipboard"


def power(to: str) -> str:
    if to == "lock":
        ctypes.WinDLL("user32").LockWorkStation()
    elif to == "sleep":                     # a moment later, or nobody would see that it was done
        threading.Timer(1.5, lambda: ctypes.WinDLL("powrprof").SetSuspendState(0, 0, 0)).start()
    else:
        tool = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "shutdown.exe")
        subprocess.run([tool, "/r" if to == "restart" else "/s", "/t", "5"], creationflags=NO_WINDOW, timeout=10, check=False)
    return {"lock": "locked", "sleep": "going to sleep", "restart": "restarting in 5 seconds", "off": "shutting down in 5 seconds"}[to]


# --- windows ------------------------------------------------------------------------------------------

def place_for(how: str, area: Rect, size: tuple[int, int]) -> Rect:
    """Where a window goes in the part of a monitor that isn't taskbar."""
    x, y = area.center
    wide, high = min(size[0], area.width), min(size[1], area.height)
    return {"left": Rect(area.left, area.top, x, area.bottom), "right": Rect(x, area.top, area.right, area.bottom),
            "top": Rect(area.left, area.top, area.right, y), "bottom": Rect(area.left, y, area.right, area.bottom),
            "center": Rect(x - wide // 2, y - high // 2, x - wide // 2 + wide, y - high // 2 + high)}[how]


def arrange(how: str, window: Window) -> str:
    """Move, size or close a window without grabbing it."""
    name = f'"{windows.clean(window.title, 60)}"'
    if window.elevated:
        raise DesktopError(f"{name} runs as administrator, so Windows won't let me move it.")
    handle, u = window.handle, ctypes.WinDLL("user32")
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    u.ShowWindowAsync.argtypes, u.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_int], [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.IsZoomed.argtypes = u.IsIconic.argtypes = [wintypes.HWND]
    if how == "close":
        u.PostMessageW(handle, 0x0010, 0, 0)            # the polite way: it may still ask whether to save
        end = time.monotonic() + 1.5
        while u.IsWindowVisible(wintypes.HWND(handle)) and time.monotonic() < end:
            time.sleep(0.05)
        return f"{name} is closed" if not u.IsWindowVisible(wintypes.HWND(handle)) else f"{name} is still there; perhaps it asks something"
    if how == "min":
        u.ShowWindowAsync(handle, 6)
        return f"{name} is out of the way"
    if how == "max":
        windows.focus(handle)
        u.ShowWindowAsync(handle, 3)
        return f"{name} is maximized"
    big = bool(u.IsZoomed(handle))
    if big or u.IsIconic(handle) or how == "restore":
        u.ShowWindowAsync(handle, 9)
        end = time.monotonic() + 1.0
        while (u.IsZoomed(handle) or u.IsIconic(handle)) and time.monotonic() < end:
            time.sleep(0.02)
    if how == "restore":
        windows.focus(handle)
        return f"{name} is back"
    areas = windows.work_areas()
    frame = windows.rect_of(handle)                     # what one sees of it; Windows counts an invisible border as well
    here = max(areas, key=lambda a: (r := a.overlap(frame)) and r.width * r.height or 0)
    if how == "other":
        if len(areas) < 2:
            raise DesktopError("There is only one monitor.")
        there = areas[(areas.index(here) + 1) % len(areas)]
        wide, high = min(frame.width, there.width), min(frame.height, there.height)
        left = min(there.left + max(frame.left - here.left, 0), there.right - wide)
        top = min(there.top + max(frame.top - here.top, 0), there.bottom - high)
        goal = Rect(left, top, left + wide, top + high)
    else:
        goal = place_for(how, here, (frame.width, frame.height))
    outer = wintypes.RECT()
    u.GetWindowRect(wintypes.HWND(handle), ctypes.byref(outer))
    if not u.SetWindowPos(handle, None, goal.left - (frame.left - outer.left), goal.top - (frame.top - outer.top),
                          goal.width + (outer.right - outer.left - frame.width), goal.height + (outer.bottom - outer.top - frame.height),
                          0x0004 | 0x4000):             # leave its place in the pile alone; don't wait for it
        raise DesktopError(f"Windows wouldn't move {name}.")
    if how == "other" and big:
        u.ShowWindowAsync(handle, 3)
    windows.focus(handle)
    return f"{name} is on the other monitor" if how == "other" else f"{name} is at the {how}" if how != "center" else f"{name} is in the middle"


# --- commands -----------------------------------------------------------------------------------------

def run(command: str, control: Control, program: str = "") -> tuple[str, str]:
    """Run a PowerShell command without a window. Returns how it ended and what it said."""
    program = program or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    whole = ("$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8\n"
             f"& {{\n{command}\n}} | Out-String -Width 200")
    folder = os.path.expanduser("~")
    try:
        process = subprocess.Popen([program, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", whole],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=folder,
                                   creationflags=NO_WINDOW)
    except OSError as error:
        raise DesktopError(f"PowerShell wouldn't start ({type(error).__name__}).") from None
    said: list[bytes] = []
    reader = threading.Thread(target=lambda: _collect(process.stdout, said), daemon=True)
    reader.start()
    end = time.monotonic() + PATIENCE
    try:
        while process.poll() is None:
            control.sleep(0.03)
            if time.monotonic() > end:
                raise DesktopError(f"That command was still running after {PATIENCE:.0f} seconds, so I stopped it.")
    finally:
        if process.poll() is None:
            _end(process)
    reader.join(1.0)
    text = b"".join(said).decode("utf-8", "replace").replace("\r\n", "\n").strip()
    if len(text) > MOST_OUTPUT:
        text = f"{text[:MOST_OUTPUT]}\n[… and {len(text) - MOST_OUTPUT:,} more characters]"
    text = re.sub(r"[ \t]+(?=\n|$)", "", text)          # tables are full of it
    how = "done" if process.returncode == 0 else f"it ended with error {process.returncode}"
    return how + ("" if text else ", and it said nothing"), f"What it said:\n{text}" if text else ""


def _collect(pipe, said: list[bytes]) -> None:
    try:
        while piece := pipe.read1(65536):
            if sum(map(len, said)) < MOST_OUTPUT * 8:
                said.append(piece)
    except (OSError, ValueError):
        pass


def _end(process: subprocess.Popen) -> None:
    """With everything it started."""
    if os.name == "nt":
        tool = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        try:
            subprocess.run([tool, "/F", "/T", "/PID", str(process.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
    process.kill()
