"""A window that is nothing but one of Windows' own lists, with 300 lines."""
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32")
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, *[ctypes.c_int] * 4,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
window = user32.CreateWindowExW(0, "LISTBOX", "Plain list", 0x10CF0000 | 0x00200000 | 0x0040, 700, 150, 320, 420, None, None, None, None)
for n in range(1, 301):
    user32.SendMessageW(window, 0x0180, 0, f"Line {n}")         # LB_ADDSTRING
message = wintypes.MSG()
while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
    user32.TranslateMessage(ctypes.byref(message))
    user32.DispatchMessageW(ctypes.byref(message))
