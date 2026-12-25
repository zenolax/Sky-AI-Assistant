"""Looking: every control with the right role, name, state and place."""
import ctypes
import io
import os
import subprocess
import sys
import threading
import time

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hands_common import Control, Rect, TestWindow, desktop, until, user32, windows  # noqa: E402

from sky.contracts import DesktopError, changed  # noqa: E402


@pytest.fixture(scope="module")
def window():
    made = TestWindow()
    yield made
    made.close()


@pytest.fixture(scope="module")
def eyes():
    return desktop()


@pytest.fixture(scope="module")
def seen(window, eyes):
    window.front()
    started = time.perf_counter()
    found = eyes.look(True)
    print(f"\nfirst look {1000 * (time.perf_counter() - started):.0f} ms")
    for e in found.elements:
        print(" ", e.id, e.role, repr(e.name), tuple(e.rect), e.value, "|", e.state, "FOCUS" if e.focused else "", "PW" if e.password else "")
    return found


def named(seen, name):
    found = [e for e in seen.elements if e.name == name]
    assert len(found) == 1, (name, found)
    return found[0]


def test_the_window(seen, window):
    assert seen.window.title == "Hands test window" and seen.window.app == "python.exe" and not seen.window.elevated
    assert seen.window.handle == window.handle and seen.elements_ok and not seen.blocked
    assert seen.monitor == windows.monitors()[0] and all(w.handle != window.handle for w in seen.windows)


# Wine never fills in values, ticks and the like (test_hands_elements.py covers those with stand-ins), so on Wine only
# "disabled" can be checked here. On a real PC everything is.
WINE = bool(os.environ.get("WINEPREFIX") or os.environ.get("SKY_WINE"))


@pytest.mark.parametrize("name, role, state, widget", [
    ("Press me", "button", "", "one"), ("Can't touch this", "button", "disabled", "off"),
    ("icon", "button", "", "icon"), ("Remember me", "checkbox", "checked", "remember"),
    ("Send reports", "checkbox", "unchecked", "reports"), ("Welcome to the test window", "text", "", "welcome"),
    ("Your name", "edit", "", "name"), ("Password", "edit", "", "secret"), ("Colour", "combo box", "collapsed", "colour"),
    ("Notes", "edit", "", "notes"), ("Row 1", "list item", "", None), ("File", "menu item", None, None), ("Large", "radio button", None, "large")])
def test_every_control(seen, window, name, role, state, widget):
    e = named(seen, name) if name != "Your name" else next(e for e in seen.elements if e.name == name and e.role == role)
    assert e.role == role and (state is None or e.state == state or (WINE and e.state == "" and state != "disabled")), e
    if widget:
        place = window.places[widget]
        if role in ("checkbox", "radio button"):                # Qt gives the box and its words, not the empty rest
            assert e.rect.overlap(place) == e.rect and place.contains(*e.rect.center), (e.rect, place)
        else:
            assert max(abs(a - b) for a, b in zip(e.rect, place)) <= 4, (e.rect, place)


def test_values_but_never_a_password(seen):
    edit = next(e for e in seen.elements if e.role == "edit" and e.name == "Your name")
    secret = named(seen, "Password")
    assert (edit.value == "Ada" or (WINE and not edit.value)) and not edit.password
    assert secret.password and secret.value == ""
    assert "hunter2" not in repr(seen.elements) and "•••" not in repr(seen.elements) and "****" not in repr(seen.elements)


def test_ids_and_order(seen):
    assert [e.id for e in seen.elements] == list(range(1, len(seen.elements) + 1))
    names = [e.name for e in seen.elements]
    assert names.index("Press me") < names.index("Second button") < names.index("Remember me") < names.index("Password")


def test_the_picture_and_the_fingerprint(seen, window, eyes):
    image, area = Image.open(io.BytesIO(seen.jpeg)), seen.area
    scale = min(1, 1280 / max(area.width, area.height))
    assert image.size == (round(area.width * scale), round(area.height * scale))
    if seen.monitor.width > 1500:
        assert seen.view and seen.view.overlap(seen.window.rect) == seen.window.rect        # the window fills the picture
    x, y = window.places["canvas"].center
    spot = round((x - area.left) * scale), round((y - area.top) * scale)
    assert all(abs(a - b) < 12 for a, b in zip(image.getpixel(spot), (0xDD, 0xE8, 0xFF))), (image.getpixel(spot), spot)
    whole = Image.open(io.BytesIO(eyes.look(True, whole=True).jpeg))
    assert abs(whole.width / whole.height - seen.monitor.width / seen.monitor.height) < 0.01
    assert not changed(seen.fingerprint, eyes.look(False).fingerprint)
    covered = desktop()
    covered._cover = lambda: [window.places["canvas"]]
    painted = covered._grab(Rect(0, 0, 1280, 720))
    assert tuple(painted[y, x, :3]) == (48, 48, 48)


def test_mss_would_see_the_same(eyes):
    import mss
    import numpy
    with mss.MSS() as shot:
        first = windows.monitors()[0]
        theirs = numpy.frombuffer(shot.grab(first).raw, numpy.uint8).reshape(first.height, first.width, 4)
    assert (abs(eyes._grab(first)[:, :, :3].astype(int) - theirs[:, :, :3]) > 3).mean() < 0.02


def test_an_open_menu_comes_first(window, eyes):
    x, y = next(e for e in eyes.look(False).elements if e.name == "File").rect.center
    eyes.click(x, y)
    time.sleep(0.6)
    found = eyes.look(False)
    print([(e.role, e.name) for e in found.elements[:4]], windows.popups_of(found.window))
    eyes.press("escape")
    names = [e.name for e in found.elements]
    assert found.window.handle == window.handle and "Save thing" in names[1] and "New thing" in names[0]
    assert all(e.role == "menu item" for e in found.elements[:3])


def test_a_hung_window_does_not_hang_us(window, eyes):
    eyes._reader.limit = 1.0
    window.front()
    window.tell("hang 4", "hanging")
    started = time.perf_counter()
    found = eyes.look(True)
    took = time.perf_counter() - started
    assert not found.elements_ok and found.jpeg and found.window.title == "Hands test window" and took < 1.8, took
    started = time.perf_counter()
    assert not eyes.look(False).elements_ok and time.perf_counter() - started < 0.6     # left alone now
    window.wait("awake", 6)
    eyes._reader.limit = 25
    eyes._reader._skip.clear()
    assert eyes.look(False).elements_ok


def test_a_picture_is_quick(window, eyes):
    monitor, times = Rect(0, 0, 1280, 720), []
    from sky.hands import screen
    for _ in range(10):
        started = time.perf_counter()
        pixels = eyes._grab(monitor)
        screen.fingerprint(pixels), screen.jpeg(pixels, 1280)
        times.append(1000 * (time.perf_counter() - started))
    print(f"\npicture and fingerprint: {sorted(times)[5]:.0f} ms at 1280x720")
    started = time.perf_counter()
    for _ in range(20):
        windows.blocked(), windows.front_window(), windows.visible_windows()
    print(f"windows: {50 * (time.perf_counter() - started):.1f} ms")


def test_settle(window, eyes):
    started = time.perf_counter()
    eyes.settle(1.5)
    assert 0.15 <= time.perf_counter() - started < 1.2


def test_a_wallpaper_that_moves_does_not_count(window, eyes):
    """Seen on a real PC. Every step took as long as it could, and nothing was ever noticed to have no effect."""
    place = windows.rect_of(window.handle)
    paper = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "restless.py"),
                              *map(str, place)])
    try:
        behind = until(lambda: user32.FindWindowExW(None, None, None, "Restless wallpaper"), 20)
        move = ctypes.WinDLL("user32").SetWindowPos
        move.argtypes = [ctypes.c_void_p, ctypes.c_void_p, *[ctypes.c_int] * 4, ctypes.c_uint]
        assert behind and move(behind, 1, 0, 0, 0, 0, 0x13)                         # 1 = below everything else
        time.sleep(0.5)
        window.front()
        area = windows.monitor_of(window.handle)
        shots = [eyes._grab(area)[:, :, :3].astype(int).copy() for _ in range(3) if not time.sleep(0.3)]
        assert (abs(shots[0] - shots[1]) > 60).mean() > 0.05, "the wallpaper doesn't move"
        before = eyes.look(False)
        assert before.window.handle == window.handle and before.elements_ok
        for _ in range(4):
            time.sleep(0.15)
            assert not changed(before.fingerprint, eyes.look(False).fingerprint)
        started = time.perf_counter()
        eyes.settle(4)
        assert time.perf_counter() - started < 1.5, "it waited for the wallpaper"
        x, y = next(e for e in before.elements if e.name == "File").rect.center
        eyes.click(x, y)
        eyes.settle(4)
        assert changed(before.fingerprint, eyes.look(False).fingerprint)            # but a menu does count
        eyes.press("escape")
    finally:
        paper.kill()


def test_an_effect_that_comes_late_is_waited_for(window, eyes):
    """The button lights up at once, like any button. What it does shows half a second later."""
    window.front()
    window.tell("late 550", "armed")
    button = window.places["one"]
    eyes.click(*button.center)
    eyes.settle(1.5, beside=button)
    assert window.events("dark"), "it didn't wait for that"


@pytest.mark.skipif(WINE, reason="Wine has no text patterns")
def test_reading_all_the_text(window, eyes):
    window.front()
    eyes.click(*window.places["notes"].center)
    story = "".join(f"Line {n} of a long story.\n" for n in range(60))
    window.tell("clear", "cleared")
    eyes.type_text(story)
    started = time.perf_counter()
    text = eyes.read()
    print(f"\nread {len(text)} characters in {1000 * (time.perf_counter() - started):.0f} ms")
    assert text.strip() == story.strip() and "hunter2" not in text


def test_element_at_and_remembering(window, eyes):
    window.front()
    eyes.look(False)
    x, y = window.places["two"].center
    started = time.perf_counter()
    found = eyes.element_at(x, y)
    print(f"\nelement_at {1000 * (time.perf_counter() - started):.0f} ms", found)
    assert found.id == 0 and (found.role, found.name) == ("button", "Second button")
    assert eyes.element_at(*window.places["secret"].center).password


def test_not_blocked(eyes):
    assert windows.blocked() == ""


def test_real_structure_sizes():
    import ctypes
    from sky.hands import win32
    assert ctypes.sizeof(win32.PROCESSENTRY32W) == 568 and ctypes.sizeof(win32.SHELLEXECUTEINFOW) == 112
    assert ctypes.sizeof(win32.INPUT) == 40 and ctypes.sizeof(win32.RAWINPUTHEADER) == 24 and ctypes.sizeof(win32.MSG) == 48
