"""Typing into Windows' own edit boxes, with Wine's Notepad and its Find window standing in for them."""
import ctypes
import os
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hands_common import desktop, until, windows  # noqa: E402
from sky.contracts import DesktopError  # noqa: E402

WINE = os.path.exists(r"Z:\usr")
pytestmark = pytest.mark.skipif(not WINE, reason="on a real PC the tasks cover Notepad")
LETTER = 'Dear Ann,\nthe Pigeon sat on a WIRE; it\'s 5:30 & "cold" 🎉 (32 F)?\n\t- grüße\n' + "With a loud coo, he'd often perspire! " * 20


def text_of(box):
    size = windows.tell_box(box, "length")
    buffer = ctypes.create_unicode_buffer(size + 2)
    user32 = ctypes.WinDLL("user32")
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
    user32.SendMessageW(box.handle, 0x0D, size + 1, buffer)
    return buffer.value.replace("\r\n", "\n")


@pytest.fixture()
def pad():
    program = subprocess.Popen(["notepad.exe"])
    assert until(lambda: (w := windows.front_window()) and w.app == "notepad.exe", 15)
    time.sleep(0.5)
    yield windows.front_window().handle
    program.kill()
    program.wait(5)


def test_a_page(pad):
    d = desktop()
    box = windows.edit_box(pad)
    assert box and box.lines and not box.secret and not box.locked
    began = time.perf_counter()
    d.type_text(LETTER, pad)
    print(f"\n{len(LETTER)} letters in {time.perf_counter() - began:.2f} s")
    assert text_of(box) == LETTER
    d.type_text("More.\n", pad)
    assert text_of(box) == LETTER + "More.\n"
    d.press("ctrl+a", pad)                                      # keys that are still on their way don't get overtaken
    d.type_text("Fresh start", pad)
    assert text_of(box) == "Fresh start"
    d.type_text("Again", pad, clear=True)
    assert text_of(box) == "Again"
    d.type_text("", pad, clear=True)
    assert text_of(box) == ""


def test_a_single_line_and_what_enter_does(pad):
    d = desktop()
    d.type_text("one two one", pad, clear=True)
    d.press("ctrl+home", pad)
    d.press("ctrl+f", pad)
    assert until(lambda: windows.front_window().handle != pad, 8)
    find = windows.front_window().handle
    box = windows.edit_box(find)
    assert box and not box.lines
    d.type_text("something", find)
    d.type_text("two", find, clear=True)
    assert text_of(box) == "two"
    d.type_text("one", find, clear=True)
    assert text_of(box) == "one"
    d.press("escape", find)
    assert until(lambda: windows.front_window().handle == pad, 8)


def test_boxes_that_are_off_limits(pad, monkeypatch):
    d = desktop()
    box = windows.edit_box(pad)
    for change, words in (({"secret": True}, "password box"), ({"locked": True}, "can't be changed")):
        monkeypatch.setattr(windows, "edit_box", lambda window, change=change: box._replace(**change))
        with pytest.raises(DesktopError, match=words):
            d.type_text("hello", pad)


def test_programs_that_mix_letters_up(pad, monkeypatch):
    """They get one letter at a time. And whatever doesn't take messages gets keys."""
    d = desktop()
    d.type_text("", pad, clear=True)
    sent, send = [], d.hands._send
    monkeypatch.setattr(d.hands, "_send", lambda *events: (sent.append(len(events)), send(*events))[1])
    box = windows.edit_box(pad)
    monkeypatch.setattr(windows, "edit_box", lambda window: None)
    monkeypatch.setattr(windows, "reads_slowly", lambda window: True)
    d.type_text("Hello you", pad)
    assert until(lambda: text_of(box) == "Hello you") and sent == [2] * 9
    monkeypatch.setattr(windows, "reads_slowly", lambda window: False)
    d.type_text("Bye now", pad, clear=True)
    assert until(lambda: text_of(box) == "Bye now")


def test_which_boxes_count():
    for name in ("Edit", "RichEditD2DPT", "RICHEDIT50W", "RichEdit20W", "WindowsForms10.EDIT.app.0.141b42a_r8_ad1", "TEdit", "TMemo"):
        assert windows._EDITS.fullmatch(name), name
    for name in ("Chrome_RenderWidgetHostHWND", "_WwG", "Scintilla", "EXCEL7", "EditorWindow", "MyEdit", ""):
        assert not windows._EDITS.fullmatch(name), name
    for name in ("Windows.UI.Core.CoreWindow", "Microsoft.UI.Content.DesktopChildSiteBridge", "WinUIDesktopWin32WindowClass", "ApplicationFrameWindow"):
        assert windows._SLOW.search(name), name
    assert not windows._SLOW.search("Chrome_WidgetWin_1")


def somebody_presses(key=0x10):
    """Shift, without the mark that ours have."""
    keybd = ctypes.WinDLL("user32").keybd_event
    keybd(key, 0, 0, 0)
    keybd(key, 0, 2, 0)


def test_dictation(pad):
    d, box = desktop(), windows.edit_box(pad)
    d.type_text("", pad, clear=True)
    for words in ("Dear Nora,", "And how are you?"):
        d.dictate(words, text_of(box)[-1:])
    assert text_of(box) == "Dear Nora, and how are you?"
    d.end_line(send=False)
    assert d.take_back(" and how are you?\n") and until(lambda: text_of(box) == "Dear Nora,", 2)
    time.sleep(0.3)
    somebody_presses()
    assert windows.idle_for() < 0.25
    assert not d.take_back("Nora,") and text_of(box) == "Dear Nora,"


def test_what_is_marked(pad):
    from sky.hands import clipboard
    d = desktop()
    d.type_text("The owl came back.\nIt was asleep.", pad, clear=True)
    clipboard.set_text("grüße 🎉\nkeep me")
    d.press("ctrl+a", pad)
    assert d.selected(copy=True) == "The owl came back.\nIt was asleep."
    assert clipboard.get_text() == "grüße 🎉\nkeep me"
    d.press("ctrl+end", pad)
    assert d.selected(copy=True) == "" and clipboard.get_text() == "grüße 🎉\nkeep me"


def test_a_slow_program_and_the_clipboard(pad):
    from sky.hands import clipboard
    d, box, user32 = desktop(), windows.edit_box(pad), ctypes.WinDLL("user32")
    d.type_text("late words", pad, clear=True)
    d.press("ctrl+a", pad)
    copy = lambda: user32.PostMessageW(ctypes.c_void_p(box.handle), 0x301, 0, 0)       # WM_COPY
    clipboard.set_text("keep me")
    assert clipboard.borrow(lambda: None, pad, .1) == ""
    before = user32.GetClipboardSequenceNumber()
    copy()
    assert until(lambda: user32.GetClipboardSequenceNumber() > before + 4 and clipboard.get_text() == "keep me", 2), "it came too late, and what was there is back"
    assert clipboard.borrow(lambda: None, pad, .1) == ""
    time.sleep(.3)
    somebody_presses()
    copy()
    time.sleep(.6)
    assert clipboard.get_text() == "late words", "that was somebody's own copy"


def test_a_drawing_on_the_clipboard_survives(pad):
    from sky.hands import clipboard
    from sky.hands.win32 import gdi32, user32
    gdi = ctypes.WinDLL("gdi32")
    gdi.CreateEnhMetaFileW.restype = gdi.CloseEnhMetaFile.restype = ctypes.c_void_p
    paper = ctypes.c_void_p(gdi.CreateEnhMetaFileW(None, None, None, None))
    gdi.Rectangle(paper, 1, 2, 30, 40)
    drawing = gdi.CloseEnhMetaFile(paper)
    size = gdi32.GetEnhMetaFileBits(drawing, 0, None)
    clipboard._open()
    user32.EmptyClipboard()
    assert user32.SetClipboardData(clipboard.DRAWING, drawing)
    user32.CloseClipboard()
    d = desktop()
    d.type_text("words", pad, clear=True)
    d.press("ctrl+a", pad)
    assert clipboard.borrow(lambda: d.press("ctrl+c", pad), pad) == "words"
    clipboard._open()
    try:
        assert len(clipboard._drawing() or b"") == size
    finally:
        user32.CloseClipboard()
