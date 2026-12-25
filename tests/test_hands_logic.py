"""Keys, text, coordinates, movement and pictures: the parts of the hands that need no Windows."""
import ctypes
import io
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from sky.contracts import DesktopError, Rect, Screen, changed
from sky.hands import screen, win32
from sky.hands.mouse_keys import KEYS, MODIFIERS, _units, absolute, batches, find_key, parse_keys, tidy_text
from sky.hands.watcher import MARK, Movement, Watcher
from sky.hands.windows import clean, largest_rest


@pytest.mark.parametrize("said, mods, key", [
    ("ctrl+shift+s", ["ctrl", "shift"], "s"), ("Ctrl + Shift + S", ["ctrl", "shift"], "s"), ("ENTER", [], "enter"),
    ("win", [], "win"), ("Windows+R", ["win"], "r"), ("f5", [], "f5"), ("alt+tab", ["alt"], "tab"),
    ("ctrl++", ["ctrl"], "+"), ("ctrl + +", ["ctrl"], "+"), ("+", [], "+"), ("ctrl+-", ["ctrl"], "-"), ("-", [], "-"),
    ("ctrl+shift++", ["ctrl", "shift"], "+"), ("ctrl-s", ["ctrl"], "s"), ("ctrl--", ["ctrl"], "-"),
    ("page down", [], "pagedown"), ("Page_Up", [], "pageup"), ("PgDn", [], "pagedown"), ("arrow up", [], "up"),
    ("down arrow", [], "down"), ("esc", [], "escape"), ("Return", [], "enter"), ("del", [], "delete"),
    ("shift+delete", ["shift"], "delete"), ("cmd+c", ["ctrl"], "c"), ("ctrl+plus", ["ctrl"], "+"), (" ", [], "space"),
    ("ctrl+ctrl+a", ["ctrl"], "a"), ("ctrl+shift", ["ctrl"], "shift"), ("print screen", [], "printscreen"),
    ("Enter key", [], "enter"), ("num5", [], "numpad5"), ("ctrl+F12", ["ctrl"], "f12"), ("?", [], "?")])
def test_keys_people_and_models_write(said, mods, key):
    assert parse_keys(said) == (mods, key)


@pytest.mark.parametrize("said, says", [
    ("ctrl+sohft+s", '"sohft"'), ("blah", '"blah"'), ("", "No key"), ("ctrl+", "missing"), ("a+b", "more than one"),
    ("ctrl+alt+delete", "Ctrl+Alt+Delete"), ("Ctrl+Alt+Del", "Ctrl+Alt+Delete"), ("foo+bar+s", '"foo" and "bar"'),
    ("tab tab", '"tab tab"')])
def test_keys_that_make_no_sense_say_why(said, says):
    with pytest.raises(DesktopError, match=".") as error:
        parse_keys(said)
    assert says in str(error.value) and str(error.value).endswith(".")


def test_keys_are_found_without_asking_windows():
    assert find_key("s", None, alone=False) == (0x53, False, [])
    assert find_key("+", None, alone=False) == (0xBB, False, [])
    assert find_key("left", None, alone=True) == (0x25, True, [])
    assert KEYS["f1"][0] == 0x70 and KEYS["f24"][0] == 0x87 and MODIFIERS["win"] == (0x5B, True)


def test_text_is_made_safe_to_type():
    assert tidy_text("a\r\nb\rc\nd\te\x00\x07\x1b\x7f") == "a\nb\nc\nd\te"
    assert tidy_text("ok\ud83d!") == "ok!" and tidy_text("🎉") == "🎉"
    assert list(batches("abcdefghij\n\tk", 8)) == ["abcdefgh", "ij", "\n", "\t", "k"]
    assert list(batches("ab🎉c")) == ["ab", "🎉", "c"]
    assert "".join(batches("x" * 100 + "\n" + "é🎉" * 9)) == "x" * 100 + "\n" + "é🎉" * 9
    assert _units("a🎉") == [0x61, 0xD83C, 0xDF89]


@pytest.mark.parametrize("left, width", [(0, 1920), (-2560, 6400), (-1920, 3840), (0, 1366), (-1080, 5000), (0, 7680)])
def test_every_pixel_can_be_hit_exactly(left, width):
    for x in range(left, left + width):
        units, _ = absolute(x, 0, left, 0, width, 100)
        assert 0 <= units <= 65535
        assert units * width // 65536 + left == x                       # what Windows makes of it, rounding down
        assert round(units * width / 65536 + 1e-9) + left == x          # or to the nearest


def test_structures_have_their_64_bit_sizes():
    sizes = {win32.INPUT: 40, win32.MOUSEINPUT: 32, win32.KEYBDINPUT: 24, win32.RAWINPUTHEADER: 24, win32.RAWMOUSE: 24,
             win32.RAWKEYBOARD: 16, win32.RAWINPUT: 48, win32.RAWINPUTDEVICE: 16, win32.MSG: 48, win32.MONITORINFO: 40,
             win32.BITMAPINFOHEADER: 40, win32.SHELLEXECUTEINFOW: 112, win32.RECT: 16, win32.POINT: 8}
    assert {s: ctypes.sizeof(s) for s in sizes} == sizes


def test_clean_makes_one_plain_line():
    assert clean("  a\r\n\tb\u200b\u200e\x07  c\ue700 ") == "a b c"
    assert clean("Inbox - Microsoft\u200b Edge") == "Inbox - Microsoft Edge"
    assert clean(None) == "" and clean("\ue8bb") == ""
    assert len(clean("word " * 100)) <= 100 and clean("x" * 101).endswith("…") and clean("x" * 100) == "x" * 100


def test_the_free_part_of_something_half_covered():
    assert largest_rest(Rect(0, 0, 100, 20), Rect(60, -50, 500, 500)) == Rect(0, 0, 60, 20)
    assert largest_rest(Rect(0, 0, 100, 20), Rect(-5, -5, 200, 200)) is None
    assert largest_rest(Rect(0, 0, 10, 10), Rect(20, 20, 30, 30)) == Rect(0, 0, 10, 10)


def _walk(movement, points, start=0.0, put=(0, 0), moves=1, every=0.033):
    told = []
    for n, spot in enumerate(points):
        if movement.sample(start + n * every, spot, put, moves, False):
            told.append(round(start + n * every, 3))
    return told


def test_a_hand_on_the_mouse_is_noticed_and_a_bump_is_not():
    m = Movement(); m.reset((0, 0), 1)
    assert _walk(m, [(0, 0), (9, 0), (18, 0), (18, 0)]) == []                       # 18 pixels: a bump
    m.reset((0, 0), 1)
    told = _walk(m, [(n * 15, 0) for n in range(40)])
    assert told and told[0] <= 0.14 and all(b - a >= 0.199 for a, b in zip(told, told[1:]))
    m.reset((0, 0), 1)
    assert _walk(m, [(n % 2, 0) for n in range(200)]) == []                         # trembling on the spot
    m.reset((0, 0), 1)
    assert _walk(m, [(n * 2, 0) for n in range(60)]) == []                          # creeping: not 40 in 0.4 s


def test_our_own_moves_are_not_the_users():
    m = Movement(); m.reset((0, 0), 1)
    assert not m.sample(0.0, (0, 0), (0, 0), 1, False)
    assert not m.sample(0.03, (300, 0), (0, 0), 1, True)                            # on our way
    assert not m.sample(0.06, (800, 0), (800, 0), 2, False)                         # there
    assert not m.sample(0.09, (800, 1), (800, 0), 2, False)
    assert not m.sample(0.12, (100, 100), (100, 100), 3, False)                     # a whole move between two samples
    assert m.sample(0.15, (170, 100), (100, 100), 3, False)                         # and then somebody else's hand
    m.reset((500, 500), 3)
    assert not m.sample(0.2, (500, 500), (100, 100), 3, False)                      # moved before we started watching
    assert not m.sample(0.3, (520, 500), (900, 500), 4, False)                      # the screen is slow: not there yet
    assert not m.sample(0.33, (900, 500), (900, 500), 4, False)
    assert not m.sample(0.4, (700, 500), (100, 500), 5, False) and m.sample(0.43, (700, 500), (100, 500), 5, False)     # no, somebody has it


def test_pictures():
    area = Rect(-200, 0, 1720, 1080)
    pixels = np.zeros((1080, 1920, 4), np.uint8)
    pixels[:, :, 0] = 200                                                           # blue
    before = screen.fingerprint(pixels)
    assert len(before) == 160 * 90 and not changed(before, screen.fingerprint(pixels))
    pixels[500:513, 700:713, :3] = 255                                              # a tick in a checkbox
    assert changed(before, screen.fingerprint(pixels))
    screen.paint_over(pixels, area, [Rect(-300, -10, -100, 20), Rect(5000, 0, 5001, 1)])
    assert (pixels[:20, :100, :3] == screen.DARK).all() and pixels[21, 101, 0] == 200
    image = Image.open(io.BytesIO(screen.jpeg(pixels, 1280)))
    assert image.size == (1280, 720) and image.format == "JPEG"
    red, green, blue = image.getpixel((900, 600))
    assert blue > 180 and red < 20 and green < 20


@pytest.mark.parametrize("size, side, want", [((2560, 1440), 1280, (1280, 720)), ((3440, 1440), 1280, (1280, 536)),
                                              ((1080, 1920), 1280, (720, 1280)), ((1280, 720), 1280, (1280, 720)),
                                              ((1024, 768), 2560, (1024, 768)), ((1366, 768), 1280, (1280, 720))])
def test_picture_sizes(size, side, want):
    assert screen.picture_size(*size, side) == want
    pixels = np.zeros((size[1], size[0], 4), np.uint8)
    assert Image.open(io.BytesIO(screen.jpeg(pixels, side))).size == want
    assert len(screen.fingerprint(pixels)) == 160 * 90
    assert Screen(None, monitor=Rect(0, 0, *size)).to_pixels(1000, 1000) == (size[0] - 1, size[1] - 1)


@pytest.mark.parametrize("size", [(1920, 1080), (1680, 1050), (2560, 1440), (3440, 1440), (1366, 768), (1080, 1920), (3840, 2160)])
def test_a_wallpaper_that_moves_is_not_a_change(size):
    """On a real PC the wallpaper was alive, so every single step "changed the screen" and waited as long as it could."""
    dice, (wide, high) = np.random.default_rng(7), size
    area, window = Rect(100, -50, 100 + wide, high - 50), Rect(100 + wide // 7, -50 + high // 9, 100 + wide * 5 // 7, -50 + high * 7 // 9)
    menu = Rect(window.right - 30, window.bottom - 40, window.right + wide // 9, window.bottom + high // 8)

    def shot(inside=0):
        pixels = dice.integers(0, 256, (high // 40 + 1, wide // 40 + 1, 4), np.uint8).repeat(40, 0).repeat(40, 1)[:high, :wide].copy()
        for r in (window, menu):
            pixels[r.top - area.top:r.bottom - area.top, r.left - area.left:r.right - area.left, :3] = 90
        x, y = window.center[0] - area.left, window.center[1] - area.top
        pixels[y:y + high // 40, x:x + wide // 40, :3] += np.uint8(inside)
        return screen.fingerprint(np.ascontiguousarray(pixels))

    first, second = shot(), shot()
    assert changed(first, second)
    assert not changed(*(screen.only(tiny, area, [window, menu]) for tiny in (first, second)))
    assert changed(*(screen.only(tiny, area, [window, menu]) for tiny in (first, shot(100))))          # but in the window it counts
    assert changed(screen.only(first, area, [window]), screen.only(second, area, [window, menu]))       # and so does a menu that opens
    button = Rect(window.center[0] - 5, window.center[1] - 5, window.center[0] + wide // 40 + 5, window.center[1] + high // 40 + 5)
    lit = [screen.without(screen.only(tiny, area, [window, menu]), area, button) for tiny in (first, shot(100))]
    assert not changed(*lit) and screen.without(first, area, None) == screen.without(first, area, Rect(-9, -999, -5, -900)) == first


def test_input_without_a_device_is_the_users_unless_it_is_marked():
    """On Windows neither ours nor a touchpad's has a device. Right after our own keys, the user's used to pass for ours."""
    watcher = Watcher.__new__(Watcher)
    watcher._hands, watcher._marks_work = SimpleNamespace(last_input=100.0), False
    assert watcher._is_ours(100.2, None, 0, True)           # maybe marks get lost on this PC, and then this was us
    assert watcher._is_ours(100.2, None, MARK, True)
    assert not watcher._is_ours(100.3, None, 0, True)       # they don't, so this Escape is somebody's
    assert watcher._is_ours(100.3, None, 0) and not watcher._is_ours(101.5, None, 0) and not watcher._is_ours(100.3, 7, 0)


# --- dictation ---

class _Pad:
    """A window that takes text, the way WindowsDesktop sees it."""

    def __init__(self, monkeypatch):
        from types import SimpleNamespace
        from sky.control import Control
        from sky.hands import desktop, elements
        self.front, self.touched, self.text, self.keys, self.knows, self.cursor = 5, False, "", [], True, elements.Cursor(False, "", "")
        monkeypatch.setattr(desktop.windows, "front_window", lambda: SimpleNamespace(handle=self.front, elevated=False, app="x.exe", kind="") if self.front else None)
        monkeypatch.setattr(desktop.windows, "idle_for", lambda: -9.0 if self.touched else 99.0)
        self.d = desktop.WindowsDesktop.__new__(desktop.WindowsDesktop)
        self.d._control, self.d._dictated = Control(), (0, 0.0)
        self.d._begin = lambda acting=False: None
        self.d._reader = SimpleNamespace(at_cursor=lambda window, control, back=1: self.cursor._replace(before=self.text[-back:] if self.knows else None))
        self.d.hands = SimpleNamespace(type_text=self._type, delete=self._delete, press=lambda keys, window=0: self.keys.append((keys, window)))

    def _type(self, text, window=0):
        assert window == self.front
        self.text += text

    def _delete(self, count, window):
        self.text = self.text[:-count]


def test_words_go_to_the_window_they_were_meant_for(monkeypatch):
    pad = _Pad(monkeypatch)
    pad.d.ready_to_write()
    assert pad.d.dictate("Hello Nora.") == "Hello Nora." and pad.d.dictate("How are you?") == " How are you?"
    pad.front = 6                                           # something has come up by itself
    with pytest.raises(DesktopError, match="Another window has come up"):
        pad.d.dictate("Fine.")
    pad.touched = True                                      # now they went there themselves
    assert pad.d.dictate("Fine.") == " Fine."
    pad.touched, pad.front = False, 5
    with pytest.raises(DesktopError, match="Another window"):
        pad.d.end_line(send=False)
    pad.touched = True
    with pytest.raises(DesktopError, match="haven't pressed Enter"):
        pad.d.end_line(send=True)
    assert pad.keys == []
    pad.d.dictate("Bye.")
    pad.d.end_line(send=True)
    assert pad.keys == [("enter", 5)]


def test_no_letters_into_a_list_of_mails(monkeypatch):
    from sky.hands import desktop
    monkeypatch.setattr(desktop, "WAKING", .25)
    pad = _Pad(monkeypatch)
    pad.cursor = pad.cursor._replace(nowhere=True)
    with pytest.raises(DesktopError, match="Click into a text box"):
        pad.d.dictate("Archive")
    assert pad.text == ""
    threading.Timer(.1, lambda: setattr(pad, "cursor", pad.cursor._replace(nowhere=False))).start()
    assert pad.d.dictate("Hello") == "Hello" and pad.text == "Hello", "a browser may need a moment to say where the cursor is"


def test_only_what_was_dictated_is_taken_back(monkeypatch):
    pad = _Pad(monkeypatch)
    said = pad.d.dictate("it's “fine”")
    pad.text = "It’s \"fine\""                              # Word has changed the quotes and the first letter
    assert pad.d.take_back(said) and pad.text == ""
    said = pad.d.dictate("see you at eight")
    pad.text = "see you at eight o'clock, as always"        # the program has added something
    assert not pad.d.take_back(said) and pad.text.endswith("always")
    pad.knows = False
    assert pad.d.take_back("always") and pad.text.endswith("as "), "it doesn't tell, and nobody has touched anything"
    pad.touched = True
    assert not pad.d.take_back("as ")


def test_after_a_new_line_something_can_be_taken_back(monkeypatch):
    pad = _Pad(monkeypatch)
    pad.d.dictate("One")
    pad.d.end_line(send=False)
    pad.text += "\r\n"
    pad.text = pad.text.replace("\r\n", "\r")               # that is how some programs tell about it
    assert pad.d.take_back("\n") and pad.text == "One"


@pytest.mark.parametrize("app, copy", [("notepad.exe", True), ("chrome.exe", True), ("pycharm64.exe", False), ("code.exe", False), ("mstsc.exe", False), ("windowsterminal.exe", False)])
def test_where_ctrl_c_can_only_copy(app, copy):
    from sky.contracts import copies
    assert copies(app) is copy
