"""The Windows calls Sky uses, each declared once and in full.

ctypes guesses the types it isn't told, and on 64-bit Windows it guesses wrong: handles and pointers get cut in
half. So every function here has its exact types. A DLL is only loaded when something in it is first used, which
keeps this module importable on any system. 64-bit Windows only.
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import (POINTER, Structure, Union, c_int16, c_int32, c_size_t, c_ssize_t, c_uint8, c_uint16, c_uint32,
                    c_void_p, c_wchar, c_wchar_p)

BOOL = INT = LONG = HRESULT = c_int32
UINT = DWORD = ULONG = c_uint32
WORD = ATOM = c_uint16
HANDLE = HWND = HDC = HMONITOR = HKL = c_void_p
LRESULT = LPARAM = LONG_PTR = c_ssize_t
WPARAM = ULONG_PTR = c_size_t

MARK = 0x0CA77B11       # every mouse and keyboard event we send carries this in dwExtraInfo


class POINT(Structure):
    _fields_ = [("x", LONG), ("y", LONG)]


class RECT(Structure):
    _fields_ = [("left", LONG), ("top", LONG), ("right", LONG), ("bottom", LONG)]


class LASTINPUTINFO(Structure):
    _fields_ = [("cbSize", UINT), ("dwTime", DWORD)]


class GUITHREADINFO(Structure):
    _fields_ = [("cbSize", DWORD), ("flags", DWORD), ("hwndActive", HWND), ("hwndFocus", HWND), ("hwndCapture", HWND),
                ("hwndMenuOwner", HWND), ("hwndMoveSize", HWND), ("hwndCaret", HWND), ("rcCaret", RECT)]


class MOUSEINPUT(Structure):
    _fields_ = [("dx", LONG), ("dy", LONG), ("mouseData", DWORD), ("dwFlags", DWORD), ("time", DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(Structure):
    _fields_ = [("wVk", WORD), ("wScan", WORD), ("dwFlags", DWORD), ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", DWORD), ("u", _INPUTUNION)]


class MSG(Structure):
    _fields_ = [("hwnd", HWND), ("message", UINT), ("wParam", WPARAM), ("lParam", LPARAM), ("time", DWORD),
                ("pt", POINT)]


class MONITORINFO(Structure):
    _fields_ = [("cbSize", DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", DWORD)]


class BITMAPINFOHEADER(Structure):
    _fields_ = [("biSize", DWORD), ("biWidth", LONG), ("biHeight", LONG), ("biPlanes", WORD), ("biBitCount", WORD),
                ("biCompression", DWORD), ("biSizeImage", DWORD), ("biXPelsPerMeter", LONG),
                ("biYPelsPerMeter", LONG), ("biClrUsed", DWORD), ("biClrImportant", DWORD)]


class RAWINPUTDEVICE(Structure):
    _fields_ = [("usUsagePage", WORD), ("usUsage", WORD), ("dwFlags", DWORD), ("hwndTarget", HWND)]


class RAWINPUTHEADER(Structure):
    _fields_ = [("dwType", DWORD), ("dwSize", DWORD), ("hDevice", HANDLE), ("wParam", WPARAM)]


class RAWMOUSE(Structure):
    _fields_ = [("usFlags", WORD), ("_pad", WORD), ("usButtonFlags", WORD), ("usButtonData", WORD),
                ("ulRawButtons", ULONG), ("lLastX", LONG), ("lLastY", LONG), ("ulExtraInformation", ULONG)]


class RAWKEYBOARD(Structure):
    _fields_ = [("MakeCode", WORD), ("Flags", WORD), ("Reserved", WORD), ("VKey", WORD), ("Message", UINT),
                ("ExtraInformation", ULONG)]


class _RAWUNION(Union):
    _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD)]


class RAWINPUT(Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("data", _RAWUNION)]


class PROCESSENTRY32W(Structure):
    _fields_ = [("dwSize", DWORD), ("cntUsage", DWORD), ("th32ProcessID", DWORD), ("th32DefaultHeapID", ULONG_PTR),
                ("th32ModuleID", DWORD), ("cntThreads", DWORD), ("th32ParentProcessID", DWORD),
                ("pcPriClassBase", LONG), ("dwFlags", DWORD), ("szExeFile", c_wchar * 260)]


class SHELLEXECUTEINFOW(Structure):
    _fields_ = [("cbSize", DWORD), ("fMask", ULONG), ("hwnd", HWND), ("lpVerb", c_wchar_p), ("lpFile", c_wchar_p),
                ("lpParameters", c_wchar_p), ("lpDirectory", c_wchar_p), ("nShow", INT), ("hInstApp", HANDLE),
                ("lpIDList", c_void_p), ("lpClass", c_wchar_p), ("hkeyClass", HANDLE), ("dwHotKey", DWORD),
                ("hMonitor", HANDLE), ("hProcess", HANDLE)]


# On 64-bit Windows there is only one calling convention, so CFUNCTYPE is right for callbacks too.
WNDENUMPROC = ctypes.CFUNCTYPE(BOOL, HWND, LPARAM)
MONITORENUMPROC = ctypes.CFUNCTYPE(BOOL, HMONITOR, HDC, POINTER(RECT), LPARAM)


class _Library:
    """A DLL that loads on first use. Each function is (result type, *argument types)."""

    def __init__(self, name: str, functions: dict[str, tuple]) -> None:
        self._name, self._functions, self._dll = name, functions, None

    def __getattr__(self, name: str):
        types = self.__dict__["_functions"].get(name)
        if types is None:
            raise AttributeError(f"{self._name}.{name} is not declared in win32.py")
        if self._dll is None:
            self._dll = ctypes.WinDLL(self._name, use_last_error=True)
        function = getattr(self._dll, name)
        function.restype, function.argtypes = types[0], list(types[1:])
        setattr(self, name, function)
        return function


user32 = _Library("user32", {
    # windows
    "GetForegroundWindow": (HWND,),
    "SetForegroundWindow": (BOOL, HWND),
    "AllowSetForegroundWindow": (BOOL, DWORD),
    "BringWindowToTop": (BOOL, HWND),
    "AttachThreadInput": (BOOL, DWORD, DWORD, BOOL),
    "ShowWindowAsync": (BOOL, HWND, INT),
    "EnumWindows": (BOOL, WNDENUMPROC, LPARAM),
    "FindWindowExW": (HWND, HWND, HWND, c_wchar_p, c_wchar_p),
    "GetWindow": (HWND, HWND, UINT),
    "GetAncestor": (HWND, HWND, UINT),
    "GetLastActivePopup": (HWND, HWND),
    "GetShellWindow": (HWND,),
    "WindowFromPoint": (HWND, POINT),
    "GetWindowThreadProcessId": (DWORD, HWND, POINTER(DWORD)),
    "GetWindowTextW": (INT, HWND, c_wchar_p, INT),
    "GetClassNameW": (INT, HWND, c_wchar_p, INT),
    "GetWindowRect": (BOOL, HWND, POINTER(RECT)),
    "GetWindowLongPtrW": (LONG_PTR, HWND, INT),
    "GetLayeredWindowAttributes": (BOOL, HWND, POINTER(DWORD), POINTER(c_uint8), POINTER(DWORD)),
    "IsWindow": (BOOL, HWND),
    "IsWindowVisible": (BOOL, HWND),
    "IsIconic": (BOOL, HWND),
    "IsZoomed": (BOOL, HWND),
    "IsHungAppWindow": (BOOL, HWND),
    # monitors and pictures
    "MonitorFromWindow": (HMONITOR, HWND, DWORD),
    "MonitorFromPoint": (HMONITOR, POINT, DWORD),
    "GetMonitorInfoW": (BOOL, HMONITOR, POINTER(MONITORINFO)),
    "EnumDisplayMonitors": (BOOL, HDC, POINTER(RECT), MONITORENUMPROC, LPARAM),
    "GetSystemMetrics": (INT, INT),
    "SetProcessDpiAwarenessContext": (BOOL, HANDLE),
    "SetThreadDpiAwarenessContext": (HANDLE, HANDLE),
    "GetDC": (HDC, HWND),
    "ReleaseDC": (INT, HWND, HDC),
    # mouse and keyboard
    "SendInput": (UINT, UINT, POINTER(INPUT), INT),
    "GetCursorPos": (BOOL, POINTER(POINT)),
    "GetLastInputInfo": (BOOL, POINTER(LASTINPUTINFO)),
    "GetAsyncKeyState": (c_int16, INT),
    "GetClipCursor": (BOOL, POINTER(RECT)),
    "GetKeyboardLayout": (HKL, DWORD),
    "MapVirtualKeyExW": (UINT, UINT, UINT, HKL),
    "VkKeyScanExW": (c_int16, c_wchar, HKL),
    "GetDoubleClickTime": (UINT,),
    # the clipboard
    "OpenClipboard": (BOOL, HWND),
    "CloseClipboard": (BOOL,),
    "EmptyClipboard": (BOOL,),
    "GetClipboardData": (HANDLE, UINT),
    "SetClipboardData": (HANDLE, UINT, HANDLE),
    "EnumClipboardFormats": (UINT, UINT),
    "IsClipboardFormatAvailable": (BOOL, UINT),
    "GetClipboardOwner": (HWND,),
    "GetClipboardSequenceNumber": (DWORD,),
    "RegisterClipboardFormatW": (UINT, c_wchar_p),
    # which desktop has the screen: ours, or the locked one with the admin prompt
    "OpenInputDesktop": (HANDLE, DWORD, BOOL, DWORD),
    "GetThreadDesktop": (HANDLE, DWORD),
    "CloseDesktop": (BOOL, HANDLE),
    "GetUserObjectInformationW": (BOOL, HANDLE, INT, c_void_p, DWORD, POINTER(DWORD)),
    # the watcher's message loop
    "CreateWindowExW": (HWND, DWORD, c_wchar_p, c_wchar_p, DWORD, INT, INT, INT, INT, HWND, HANDLE, HANDLE, c_void_p),
    "DestroyWindow": (BOOL, HWND),
    "GetMessageW": (BOOL, POINTER(MSG), HWND, UINT, UINT),
    "DispatchMessageW": (LRESULT, POINTER(MSG)),
    "PostMessageW": (BOOL, HWND, UINT, WPARAM, LPARAM),
    "GetGUIThreadInfo": (BOOL, DWORD, POINTER(GUITHREADINFO)),
    "SendMessageTimeoutW": (LPARAM, HWND, UINT, WPARAM, LPARAM, UINT, UINT, POINTER(ctypes.c_size_t)),
    "SetTimer": (ULONG_PTR, HWND, ULONG_PTR, UINT, c_void_p),
    "KillTimer": (BOOL, HWND, ULONG_PTR),
    "RegisterHotKey": (BOOL, HWND, INT, UINT, UINT),
    "UnregisterHotKey": (BOOL, HWND, INT),
    "RegisterRawInputDevices": (BOOL, POINTER(RAWINPUTDEVICE), UINT, UINT),
    "GetRegisteredRawInputDevices": (UINT, POINTER(RAWINPUTDEVICE), POINTER(UINT), UINT),
    "GetRawInputData": (UINT, HANDLE, UINT, c_void_p, POINTER(UINT), UINT),
})

kernel32 = _Library("kernel32", {
    "GetCurrentProcess": (HANDLE,),
    "GetCurrentProcessId": (DWORD,),
    "GetCurrentThreadId": (DWORD,),
    "GetTickCount": (DWORD,),
    "OpenProcess": (HANDLE, DWORD, BOOL, DWORD),
    "GetProcessId": (DWORD, HANDLE),
    "CloseHandle": (BOOL, HANDLE),
    "QueryFullProcessImageNameW": (BOOL, HANDLE, DWORD, c_wchar_p, POINTER(DWORD)),
    "CreateToolhelp32Snapshot": (HANDLE, DWORD, DWORD),
    "Process32FirstW": (BOOL, HANDLE, POINTER(PROCESSENTRY32W)),
    "Process32NextW": (BOOL, HANDLE, POINTER(PROCESSENTRY32W)),
    "CreateWaitableTimerW": (HANDLE, c_void_p, BOOL, c_wchar_p),
    "SetWaitableTimer": (BOOL, HANDLE, POINTER(ctypes.c_int64), INT, c_void_p, c_void_p, BOOL),
    "CancelWaitableTimer": (BOOL, HANDLE),
    "SetThreadExecutionState": (DWORD, DWORD),
    "GlobalAlloc": (HANDLE, UINT, ctypes.c_size_t),
    "GlobalLock": (c_void_p, HANDLE),
    "GlobalUnlock": (BOOL, HANDLE),
    "GlobalSize": (ctypes.c_size_t, HANDLE),
    "GlobalFree": (HANDLE, HANDLE),
})

advapi32 = _Library("advapi32", {
    "OpenProcessToken": (BOOL, HANDLE, DWORD, POINTER(HANDLE)),
    "GetTokenInformation": (BOOL, HANDLE, INT, c_void_p, DWORD, POINTER(DWORD)),
})

gdi32 = _Library("gdi32", {
    "CreateCompatibleDC": (HDC, HDC),
    "CreateDIBSection": (HANDLE, HDC, POINTER(BITMAPINFOHEADER), UINT, POINTER(c_void_p), HANDLE, DWORD),
    "SelectObject": (HANDLE, HDC, HANDLE),
    "BitBlt": (BOOL, HDC, INT, INT, INT, INT, HDC, INT, INT, DWORD),
    "GdiFlush": (BOOL,),
    "DeleteObject": (BOOL, HANDLE),
    "DeleteDC": (BOOL, HDC),
    "GetEnhMetaFileBits": (UINT, HANDLE, UINT, c_void_p),
    "SetEnhMetaFileBits": (HANDLE, UINT, c_void_p),
    "DeleteEnhMetaFile": (BOOL, HANDLE),
})

dwmapi = _Library("dwmapi", {"DwmGetWindowAttribute": (HRESULT, HWND, DWORD, c_void_p, DWORD)})

shell32 = _Library("shell32", {
    "ShellExecuteExW": (BOOL, POINTER(SHELLEXECUTEINFOW)),
    "SHQueryUserNotificationState": (HRESULT, POINTER(INT)),
})

shlwapi = _Library("shlwapi", {
    "AssocQueryStringW": (HRESULT, DWORD, INT, c_wchar_p, c_wchar_p, c_wchar_p, POINTER(DWORD)),
})

ole32 = _Library("ole32", {"CoInitializeEx": (HRESULT, c_void_p, DWORD), "CoUninitialize": (None,)})

_ready = threading.local()


def prepare_thread() -> None:
    """Make this thread see real pixels, whatever the rest of the program does. Cheap to call again."""
    if not getattr(_ready, "pixels", False):
        try:
            user32.SetThreadDpiAwarenessContext(-4)     # per monitor, version 2
        except (AttributeError, OSError):
            pass                                        # Windows older than 10 1703
        _ready.pixels = True


def prepare_com() -> None:
    """Join the multithreaded COM apartment, and make sure comtypes does the same when it is imported here."""
    import sys
    sys.coinit_flags = 0
    if not getattr(_ready, "com", False):
        ole32.CoInitializeEx(None, 0)
        _ready.com = True
