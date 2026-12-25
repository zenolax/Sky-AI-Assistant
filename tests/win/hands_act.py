"""Acting: clicks, typing, shortcuts, dragging, scrolling, windows, and letting go when interrupted."""
import ctypes
import os
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hands_common import Control, Rect, TestWindow, desktop, nothing_held, until, user32, windows  # noqa: E402

from sky.contracts import DesktopError, Interrupted  # noqa: E402

shove = ctypes.WinDLL("user32").SetCursorPos        # what a hand on the mouse does to the pointer
TEXT = "Héllo, wörld! 你好 🎉\n\ttab"


@pytest.fixture(scope="module")
def window():
    made = TestWindow()
    yield made
    made.close()


@pytest.fixture
def control():
    made = Control()
    made.begin()
    return made


@pytest.fixture
def hands(window, control):
    window.front()
    made = desktop(control)
    made._begin()
    yield made
    assert nothing_held()


def later(seconds, action):
    threading.Timer(seconds, action).start()


def test_clicks_press_the_right_button(window, hands):
    for name in ("one", "two", "icon"):
        before = len(window.events("clicked"))
        started = time.perf_counter()
        hands.click(*window.places[name].center)
        took = time.perf_counter() - started
        assert window.wait("clicked", after=before)["name"] == name and took < 0.9, took
    spot = window.places["icon"].center
    assert windows.cursor() == spot == hands.hands.put
    before = len(window.events("toggled"))
    box = window.places["remember"]
    hands.click(box.left + 20, box.center[1])
    assert window.wait("toggled", after=before)["on"] is False


def test_two_single_clicks_stay_single_and_a_double_is_a_double(window, hands):
    x, y = window.places["canvas"].center
    hands.click(x, y)
    hands.click(x, y)
    time.sleep(0.2)
    assert len(window.events("press")) == 2 and not window.events("double")
    hands.click(x, y, count=2)
    assert window.wait("double")
    hands.click(x + 40, y, "right")
    assert until(lambda: window.events("press")[-1]["button"] == "RightButton")


def test_the_password_and_disabled_things_are_not_touched_by_accident(window, hands):
    hands.click(*window.places["off"].center)
    time.sleep(0.2)
    assert all(e["name"] != "off" for e in window.events("clicked"))


def test_a_window_coming_up_under_the_pointer_is_not_clicked(window, hands):
    owners = iter([1, 2])
    hands._owner_of = lambda x, y: next(owners)
    before = len(window.events("clicked"))
    with pytest.raises(DesktopError, match="at the last moment"):
        hands.click(*window.places["one"].center)
    time.sleep(0.2)
    assert len(window.events("clicked")) == before


def test_a_hand_on_the_mouse_does_not_shift_a_click(window, hands):
    x, y = window.places["one"].center
    before, presses = len(window.events("clicked")), len(window.events("press"))
    hands._may_touch = lambda x, y, window=0: lambda: shove(x + 90, y + 60)     # pulled away at the last moment
    with pytest.raises(DesktopError, match="moved at the last moment"):
        hands.click(x, y)
    time.sleep(0.2)
    assert len(window.events("clicked")) == before and len(window.events("press")) == presses


def test_when_told_to_go_on_a_hand_on_the_mouse_is_no_reason_to_miss(window, hands):
    x, y = window.places["one"].center
    before = len(window.events("clicked"))
    real = hands._may_touch
    hands._may_touch = lambda x, y, window=0: lambda: shove(x + 90, y + 60)     # pulled away at the last moment
    hands._control.goes_on = True
    try:
        hands.click(x, y)
        assert until(lambda: len(window.events("clicked")) == before + 1) and window.events("clicked")[-1]["name"] == "one"
        hands._may_touch = real
        window.tell("clear", "cleared")
        hands.click(*window.places["notes"].center)
        press = ctypes.WinDLL("user32").keybd_event
        press(0x57, 0x11, 0, 0)                             # they hold W down, and let go of it half a second later
        threading.Timer(.5, press, (0x57, 0x11, 2, 0)).start()
        began = time.monotonic()
        hands.type_text("hello", window.handle)
        assert time.monotonic() - began > .4 and until(lambda: window.state()["notes"].endswith("hello")), window.state()["notes"]
        assert set(window.state()["notes"].removesuffix("hello")) <= {"w"}
    finally:
        hands._control.goes_on = False


def test_pressing_and_letting_go_happen_on_the_spot(window, hands, monkeypatch):
    """Even when the pointer gets pulled away between the check and the press, or while the button is down."""
    from sky.hands import mouse_keys
    area = window.places["canvas"]
    x, y = area.left + 60, area.top + 40
    real = mouse_keys.windows.pointer
    def away(sleep=time.sleep):
        shove(area.right - 20, area.bottom - 20)
        sleep(0.08)                                         # Wine hears from X about a move once more, a little later
    def pointer():
        found = real()
        away()
        return found
    def sleep(seconds, sleep=time.sleep):
        sleep(seconds)
        if hands.hands._down and threading.current_thread() is threading.main_thread():
            away(sleep)
    hands.hands.move = lambda x, y: shove(x, y)
    presses, releases = len(window.events("press")), len(window.events("release"))
    monkeypatch.setattr(mouse_keys.windows, "pointer", pointer)
    monkeypatch.setattr(mouse_keys.time, "sleep", sleep)
    hands.click(x, y)
    monkeypatch.undo()
    for what, after in (("press", presses), ("release", releases)):
        event = window.wait(what, after=after)
        assert abs(event["x"] - x) <= 1 and abs(event["y"] - y) <= 1, (what, event, (x, y))


def test_keys_only_go_to_the_window_they_are_meant_for(window, hands):
    window.tell("clear", "cleared")
    hands.click(*window.places["notes"].center)
    for action in (lambda: hands.type_text("oops", 12345), lambda: hands.press("a", 12345)):
        with pytest.raises(DesktopError, match="Another window has come to the front"):
            action()
    assert hands.front_handle() == window.handle
    hands.type_text("yes", window.handle)
    hands.press("!", window.handle)
    assert until(lambda: window.state()["notes"] == "yes!"), window.state()["notes"]


def test_a_dialog_of_the_same_program_at_the_last_moment(window, hands):
    before = len(window.events("clicked"))
    move = hands.hands.move
    def slow(x, y):
        window.tell("cover", "covered")
        assert until(lambda: windows.front_window().title == "Second window")
        move(x, y)
    hands.hands.move = slow
    try:
        with pytest.raises(DesktopError, match="at the last moment"):
            hands.click(*window.places["two"].center, window=window.handle)
        with pytest.raises(DesktopError, match="Another window has come to the front"):
            hands.click(*window.places["two"].center, window=window.handle)
    finally:
        window.tell("uncover", "uncovered")
    time.sleep(0.2)
    assert len(window.events("clicked")) == before


def test_typing_arrives_intact(window, hands):
    window.tell("clear", "cleared")
    hands.click(*window.places["notes"].center)
    hands.type_text(TEXT)
    assert until(lambda: window.state()["notes"] == TEXT), window.state()["notes"]
    window.tell("clear", "cleared")
    long = "".join(f"{n} The quick brown fox jumps over the lazy dog. " for n in range(20))
    started = time.perf_counter()
    hands.type_text(long.strip() + "\r\nend")
    took = time.perf_counter() - started
    print(f"\n{len(long)} characters in {took:.1f} s: {len(long) / took:.0f} a second")
    assert until(lambda: window.state()["notes"] == long.strip() + "\nend", 6)


def test_every_listed_row_can_be_clicked(window, hands):
    """Right after scrolling, the first and the last row may be cut off, and the wrong one is worse than none."""
    window.front()
    area = window.places["rows"]
    for notches in (3, 5, 1):
        hands.scroll(*area.center, "down", notches)
        hands.settle(1.0)
        rows = [e for e in hands.look(False).elements if e.name.startswith("Row ")]
        assert len(rows) >= 5
        for row in (rows[0], rows[-1], rows[len(rows) // 2]):
            before = len(window.events("row"))
            assert hands.element_at(*row.rect.center).name == row.name
            hands.click(*row.rect.center)
            assert window.wait("row", after=before)["text"] == row.name, [r.name for r in rows]
            now = [e for e in hands.look(False).elements if e.name.startswith("Row ")]     # a click may scroll it into view
            assert row.name in [e.name for e in now]
            rows = [next((e for e in now if e.name == r.name), r) for r in rows]


@pytest.mark.skipif(os.path.exists(r"Z:\\"), reason="Wine doesn't say what is in a plain Windows list")
def test_a_plain_list_goes_there_by_itself(hands):
    """What browsers and Windows' own lists can do: show something far away at once, without turning the wheel."""
    other = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "plain_list.py")])
    try:
        handle = until(lambda: next((w.handle for w in windows.visible_windows() if w.title == "Plain list"), 0), 10)
        assert windows.focus(handle)
        spot = windows.describe(handle).rect.center

        def about(eyes):
            named = eyes._uia.CreatePropertyCondition(30005, "Line 250")
            found = eyes._uia.ElementFromHandle(handle).FindAllBuildCache(4, named, eyes._full)
            return [(c.CachedName, c.CachedControlType, eyes._raw(c).rect, bool(c.GetCurrentPattern(10017)))
                    for c in map(found.GetElement, range(found.Length))]
        job = hands._reader._send(about)
        job.done.wait(8)
        print("\nwhat Windows says about line 250:", job.result, "failed" if job.failed else "")
        for text, down in (("Line 250", True), ("line 25", False), ("Line 299", True), ("Line 7", True)):      # the last is above
            started = time.perf_counter()
            assert hands.reveal(text, spot, down)
            took = time.perf_counter() - started
            hands.settle(1.0)
            found = [e.name for e in hands.look(False).elements]
            print(f"{text}: {took * 1000:.0f} ms, now {found[:2]} to {found[-1:]}")
            assert text.casefold() in [name.casefold() for name in found]
        assert not hands.reveal("Line 999", spot, True)
    finally:
        other.kill()


def test_emoji_after_a_hiccup(window, hands):
    """The program stalls for a moment, as when it loads a font. What was typed meanwhile must still come out in order."""
    text = "ab cd 🎉 ef 🎂 gh"
    hands.click(*window.places["notes"].center)
    wrong = []
    for _ in range(4):
        window.tell("clear", "cleared")
        window.tell("hang 0.5", "hanging")
        hands.type_text(text)
        time.sleep(0.3)
        if (found := window.state()["notes"]) != text:
            wrong.append(found)
    assert not wrong


def test_shortcuts_and_keys(window, hands):
    for keys, name in (("ctrl+shift+s", "Save thing"), ("Ctrl+N", "New thing")):
        before = len(window.events("action"))
        hands.press(keys)
        assert window.wait("action", after=before)["name"] == name
    window.tell("clear", "cleared")
    hands.click(*window.places["name"].center)
    for keys in ("a", "b", "shift+c", "left", "backspace", "end", "?", "é", "home", "delete", "end", "space", "5"):
        hands.press(keys)
    assert until(lambda: window.state()["name"] == "C?é 5"), window.state()["name"]
    hands.press("ctrl+a"); hands.press("delete")
    assert until(lambda: window.state()["name"] == "")
    with pytest.raises(DesktopError, match='"blorp"'):
        hands.press("ctrl+blorp")


def test_dragging(window, hands):
    area = window.places["canvas"]
    start, end = (area.left + 50, area.top + 40), (area.right - 60, area.bottom - 30)
    before = len(window.events("release"))
    hands.drag(*start, *end)
    release = window.wait("release", after=before)
    drags = [e for e in window.events("drag") if e["held"] == "1"]
    assert abs(release["x"] - end[0]) <= 1 and abs(release["y"] - end[1]) <= 1 and len(drags) > 8
    press = window.events("press")[-1]
    assert abs(press["x"] - start[0]) <= 1 and abs(press["y"] - start[1]) <= 1


def test_scrolling(window, hands):
    x, y = window.places["rows"].center
    hands.scroll(x, y, "down", 5)
    assert until(lambda: window.state()["row"] >= 10)
    down = window.state()["row"]
    hands.scroll(x, y, "up", 2)
    assert until(lambda: window.state()["row"] < down)
    cx, cy = window.places["canvas"].center
    hands.scroll(cx, cy, "right", 1)
    assert until(lambda: any(e["dx"] for e in window.events("wheel")))
    with pytest.raises(DesktopError, match="sideways"):
        hands.scroll(x, y, "sideways", 1)


@pytest.mark.parametrize("end", ["stop", "pause"])
def test_interrupted_while_typing(window, control, hands, end):
    window.tell("clear", "cleared")
    hands.click(*window.places["notes"].center)
    later(0.3, getattr(control, end))
    started = time.perf_counter()
    with pytest.raises(Interrupted):
        hands.type_text("abcdefgh" * 500)
    assert time.perf_counter() - started < 0.8 and nothing_held()
    time.sleep(0.2)
    typed = window.state()["notes"]
    assert 20 < len(typed) < 1500 and ("abcdefgh" * 500).startswith(typed)


@pytest.mark.parametrize("end", ["stop", "pause"])
def test_interrupted_while_dragging(window, control, hands, end):
    area = window.places["canvas"]
    before, escapes = len(window.events("release")), len(window.events("escape"))
    later(0.55, getattr(control, end))
    with pytest.raises(Interrupted):
        hands.drag(area.left + 20, area.top + 20, area.right - 20, area.bottom - 20)
    assert nothing_held() and window.wait("release", after=before)
    assert window.state()["buttons"] == 0
    assert window.wait("escape", after=escapes)             # what was being dragged goes back instead of being dropped here


def test_interrupted_in_a_shortcut(window, control, hands):
    real = hands.hands._nap
    def nap(seconds):
        control.pause()
        real(seconds)
    hands.hands._nap = nap
    hands.hands._get_ready = lambda: None
    with pytest.raises(Interrupted):
        hands.press("ctrl+shift+s")
    assert nothing_held() and window.state()["mods"] == 0


def test_an_error_in_the_middle_lets_go(window, hands):
    def place(x, y): raise DesktopError("nope")
    hands.hands.move = lambda x, y: None
    hands.hands._place = place
    with pytest.raises(DesktopError, match="nope"):
        hands.drag(*window.places["canvas"].center, *window.places["canvas"].center)
    assert nothing_held()


def test_another_window_coming_up_stops_the_typing(window, hands):
    window.tell("clear", "cleared")
    hands.click(*window.places["notes"].center)
    later(0.5, lambda: window.tell("cover"))
    with pytest.raises(DesktopError, match=r"Another window came to the front after \d+ of 8000 characters") as error:
        hands.type_text("12345678" * 1000)
    said = int(str(error.value).split("after ")[1].split()[0])
    time.sleep(0.3)
    window.tell("uncover", "uncovered")
    typed = window.state()["notes"]
    assert ("12345678" * 1000).startswith(typed) and 0 <= said - len(typed) <= 24, (said, len(typed))


def test_a_modifier_the_user_holds_is_waited_for(window, hands):
    from sky.hands.mouse_keys import _key
    window.tell("clear", "cleared")
    hands.click(*window.places["name"].center)
    hands.hands._send(_key(0x10, 0x2A, 0))
    later(0.4, lambda: hands.hands._send(_key(0x10, 0x2A, 2)))
    started = time.perf_counter()
    hands.type_text("ok")
    assert time.perf_counter() - started > 0.35 and until(lambda: window.state()["name"] == "ok")


def test_our_own_window_is_refused(window, hands):
    ready, done = threading.Event(), threading.Event()
    own = {}
    def ours():
        from sky.hands.win32 import MSG
        import ctypes
        own["window"] = user32.CreateWindowExW(8, "STATIC", "Sky itself", 0x10CF0000, 700, 420, 300, 200, None, None, None, None)
        user32.SetForegroundWindow(own["window"])
        ready.set()
        while not done.is_set():
            message = MSG()
            user32.PostMessageW(own["window"], 0, 0, 0)
            user32.GetMessageW(ctypes.byref(message), None, 0, 0)
            user32.DispatchMessageW(ctypes.byref(message))
            time.sleep(0.01)
        user32.DestroyWindow(own["window"])
    thread = threading.Thread(target=ours); thread.start(); ready.wait(5)
    try:
        assert until(lambda: user32.GetForegroundWindow() == own["window"])
        for action in (lambda: hands.click(800, 500), lambda: hands.scroll(800, 500, "down", 1),
                       lambda: hands.drag(*window.places["one"].center, 800, 500)):
            with pytest.raises(DesktopError, match="Sky itself"):
                action()
        for action in (lambda: hands.type_text("yes"), lambda: hands.press("enter")):
            with pytest.raises(DesktopError, match="Sky's own window"):
                action()
        assert hands.element_at(800, 500) is None
        front = windows.front_window()
        assert front.handle == window.handle and "Sky itself" not in [w.title for w in windows.visible_windows()]
    finally:
        done.set(); thread.join(5)


def test_an_elevated_window_is_refused(window, hands, monkeypatch):
    monkeypatch.setattr(windows, "_look_up", lambda pid: ("boss.exe", True))
    with pytest.raises(DesktopError, match="runs as administrator"):
        hands.click(*window.places["one"].center)
    with pytest.raises(DesktopError, match="runs as administrator"):
        hands.type_text("x")
    seen = hands.look(True)
    assert seen.window.elevated and not seen.elements_ok and not seen.elements and seen.jpeg


def test_switching_and_minimised_windows(window, hands):
    window.tell("cover", "covered")
    assert until(lambda: windows.front_window().title == "Second window")
    assert hands.switch_to("hands test") == "Hands test window" and windows.front_window().handle == window.handle
    window.tell("uncover", "uncovered")
    window.tell("minimise", "minimised")
    assert until(lambda: user32.IsIconic(window.handle))
    assert hands.switch_to("Hands test window") == "Hands test window"
    assert until(lambda: windows.front_window() and windows.front_window().handle == window.handle)
    with pytest.raises(DesktopError, match='No open window matches "Minecraft"'):
        hands.switch_to("Minecraft")


def test_opening_apps(window, hands):
    assert hands.open_app("notepad") == "Notepad"
    first = windows.front_window()
    assert first.app == "notepad.exe"
    window.front()
    assert hands.open_app("Notepad") == "Notepad" and windows.front_window().handle == first.handle
    assert hands.open_app("a new notepad window") == "Notepad" and windows.front_window().handle != first.handle
    with pytest.raises(DesktopError, match='No app called "zorblatt" is installed'):       # nothing anybody could really have
        hands.open_app("zorblatt")
    assert hands.has_app("notepad") == "Notepad" and hands.has_app("zorblatt") == hands.has_app("note") == ""
    for w in windows.visible_windows():                     # tidy up, but only what is empty
        if w.app == "notepad.exe" and w.title.startswith(("Untitled", "Unbenannt")):
            user32.PostMessageW(w.handle, 0x10, 0, 0)
    with pytest.raises(DesktopError, match="not a link I open"):
        hands.open_url("file:///c:/windows/notepad.exe")


def test_the_shell_lists_a_folder():
    from sky.hands.apps import _shell_folder
    found = []
    thread = threading.Thread(target=lambda: found.extend(_shell_folder("C:\\windows")))
    thread.start(); thread.join(20)
    assert any(app.name.lower().startswith("explorer") for app in found) and all(app.id for app in found)


@pytest.mark.skipif(not os.path.exists(r"Z:\\usr"), reason="knows the test box's one little screen")
def test_full_screen_and_monitors(window, hands):
    assert windows.monitors() == [Rect(0, 0, 1280, 720)] and not windows.full_screen_app()
    assert not windows.full_screen_app(Rect(0, 0, 1280, 720))


def test_a_game_in_a_window_is_a_game_when_windows_says_so(window, hands, monkeypatch):
    import winreg
    windows.focus(window.handle)
    monkeypatch.setattr(windows, "_known_games", (-1e9, frozenset()))
    assert not windows.playing()
    place = r"System\GameConfigStore\Children\{test}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, place) as key:
        winreg.CreateKey(winreg.HKEY_CURRENT_USER, place + "2").Close()        # one without a path
        winreg.SetValueEx(key, "MatchedExeFullPath", 0, winreg.REG_SZ, sys.executable.upper())
    try:
        assert not windows.playing()                        # it has just looked
        monkeypatch.setattr(windows, "_known_games", (-1e9, frozenset()))
        assert windows.playing() and not windows.full_screen_app()
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, place)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, place + "2")
