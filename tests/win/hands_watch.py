"""The watcher: hotkey, the user's own mouse and keyboard, and nothing at all while the guard is off."""
import ctypes
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hands_common import Control, TestWindow, desktop, until, user, user32, windows  # noqa: E402

if not os.path.exists(r"Z:\usr\bin\xdotool"):
    pytest.skip("only Wine can play the user here; on a real PC, move the mouse yourself", allow_module_level=True)

from sky.hands import win32  # noqa: E402
from sky.hands.mouse_keys import _key  # noqa: E402
from sky.hands.watcher import Watcher  # noqa: E402


def registered() -> int:
    count = win32.UINT()
    user32.GetRegisteredRawInputDevices(None, ctypes.byref(count), ctypes.sizeof(win32.RAWINPUTDEVICE))
    return count.value


@pytest.fixture(scope="module")
def window():
    made = TestWindow()
    yield made
    made.close()


@pytest.fixture
def scene(window):
    window.front()
    d = desktop()
    told, summoned = [], []
    watcher = Watcher(lambda: summoned.append(time.monotonic()), lambda kind: told.append((time.monotonic(), kind)), d)
    watcher.start()
    yield d, watcher, told, summoned
    watcher.close()
    assert registered() == 0


def kinds(told):
    return [kind for _, kind in told]


def test_the_hotkey_summons_and_can_be_changed(scene):
    d, watcher, told, summoned = scene
    assert watcher.set_hotkey("ctrl+alt+b")
    user("key", "ctrl+alt+b")
    assert until(lambda: len(summoned) == 1) and not told
    assert watcher.set_hotkey("Ctrl + Alt + B") and watcher.set_hotkey("ctrl+shift+f9")
    user("key", "ctrl+alt+b"); time.sleep(0.3)
    assert len(summoned) == 1
    user("key", "ctrl+shift+F9")
    assert until(lambda: len(summoned) == 2)
    assert not watcher.set_hotkey("b") and not watcher.set_hotkey("nonsense+x") and not watcher.set_hotkey("ctrl+alt")
    user("key", "ctrl+shift+F9")
    assert until(lambda: len(summoned) == 3)
    assert watcher.set_hotkey("")
    user("key", "ctrl+shift+F9"); time.sleep(0.3)
    assert len(summoned) == 3


def test_a_hotkey_somebody_else_has_keeps_the_old_one(scene):
    d, watcher, told, summoned = scene
    assert watcher.set_hotkey("ctrl+alt+b")
    assert user32.RegisterHotKey(None, 99, 2 | 1, 0x4B)             # ctrl+alt+k, held by this thread
    try:
        assert watcher.set_hotkey("ctrl+alt+k") is False
    finally:
        user32.UnregisterHotKey(None, 99)
    user("key", "ctrl+alt+b")
    assert until(lambda: len(summoned) == 1)


def test_nothing_is_seen_while_the_guard_is_off(scene, window):
    d, watcher, told, summoned = scene
    assert registered() == 0
    user("mousemove", "300", "300", "mousemove", "700", "500", "click", "1", "key", "a", "key", "Escape")
    time.sleep(0.4)
    assert told == []
    watcher.guard(True)
    assert registered() == 2
    watcher.guard(False)
    assert registered() == 0
    user("mousemove", "100", "100", "key", "a"); time.sleep(0.4)
    assert told == []


def test_the_users_keys_and_clicks(scene, window):
    d, watcher, told, summoned = scene
    watcher.set_hotkey("ctrl+alt+b")
    watcher.guard(True)
    user("key", "shift"); user("key", "ctrl"); user("key", "ctrl+alt+b"); time.sleep(0.3)
    assert kinds(told) == [] and len(summoned) == 1
    user("key", "a")
    assert until(lambda: kinds(told) == ["key"]), told
    user("key", "Escape")
    assert until(lambda: kinds(told) == ["key", "escape"]), told
    time.sleep(0.5)
    user("click", "1")
    assert until(lambda: "click" in kinds(told)), told


def test_the_users_mouse(scene, window):
    d, watcher, told, summoned = scene
    user("mousemove", "400", "300"); time.sleep(0.1)
    watcher.guard(True)
    started = time.monotonic()
    while time.monotonic() - started < 0.45:                        # the grace period
        user("mousemove_relative", "--", "25", "0", "mousemove_relative", "--", "-25", "3")
    assert told == []
    time.sleep(0.9)
    user("mousemove_relative", "--", "9", "0", "mousemove_relative", "--", "9", "0"); time.sleep(0.5)
    assert told == []                                               # a bump
    started = time.monotonic()
    while time.monotonic() - started < 1.5:
        user("mousemove_relative", "--", "60", "0", "sleep", "0.03", "mousemove_relative", "--", "-60", "0", "sleep", "0.03")
    assert set(kinds(told)) == {"move"} and 3 <= len(told) <= 9
    assert all(b - a >= 0.195 for (a, _), (b, _) in zip(told, told[1:]))
    count = len(told); time.sleep(0.7)
    assert len(told) == count                                       # still again


def test_our_own_hands_are_never_reported(scene, window):
    d, watcher, told, summoned = scene
    real, seen = watcher._is_ours, set()
    watcher._is_ours = lambda now, device, mark, matters=False: seen.add((bool(device), hex(mark))) or real(now, device, mark, matters)
    watcher.guard(True)
    time.sleep(0.8)
    for name in ("notes", "canvas", "one", "notes"):
        d.click(*window.places[name].center)
    d.type_text("hello there\nyou 🎉")
    d.press("ctrl+a"); d.press("escape"); d.press("f5")
    d.scroll(*window.places["rows"].center, "down", 3)
    d.drag(*window.places["canvas"].center, *window.places["canvas"][:2])
    time.sleep(0.4)
    print("\nour own input looks like (has a device, mark):", seen)
    assert told == [], told
    user("mousemove", "900", "300", "sleep", "0.05", "mousemove", "960", "330"); time.sleep(0.3)
    assert "move" in kinds(told)                                    # but the user still is
    assert windows.pointer() != d.hands.put


def test_taking_over_in_the_middle_of_a_drag(scene, window):
    d, watcher, told, summoned = scene
    control = d._control
    control.begin()
    watcher._on_user = lambda kind: (told.append((time.monotonic(), kind)), control.stop())
    watcher.guard(True)
    time.sleep(0.8)
    from sky.contracts import Interrupted
    area = window.places["canvas"]
    threading.Timer(0.5, lambda: user("key", "Escape")).start()
    with pytest.raises(Interrupted):
        for _ in range(5):
            d.drag(area.left + 10, area.top + 10, area.right - 10, area.bottom - 10)
    assert kinds(told)[0] == "escape" and until(lambda: window.state()["buttons"] == 0)


def test_a_touchpad_right_after_our_own_keys(scene, window):
    """Some input has no device: touchpads, remote control. Coming right after ours, it used to be taken for ours."""
    d, watcher, told, summoned = scene
    def unmarked(*events):
        for event in events:
            (event.mi if event.type == 0 else event.ki).dwExtraInfo = 0
            assert user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event))
    from sky.hands.mouse_keys import _mouse
    watcher.guard(True)
    time.sleep(0.8)
    d.click(*window.places["notes"].center)
    d.type_text("abc")
    unmarked(_key(0x51, 0x10, 0), _key(0x51, 0x10, 2))
    assert until(lambda: kinds(told) == ["key"]), told
    d.type_text("def")
    unmarked(_mouse(2), _mouse(4))
    assert until(lambda: kinds(told) == ["key", "click"]), told
    d.press("f5")
    unmarked(_key(0x1B, 1, 0), _key(0x1B, 1, 2))
    assert until(lambda: kinds(told) == ["key", "click", "escape"]), told


def test_a_failing_callback_does_not_end_the_watch(scene, window):
    d, watcher, told, summoned = scene
    def bad(kind):
        told.append((0, kind)); raise ValueError("oops")
    watcher._on_user = bad
    watcher.guard(True)
    user("key", "a"); user("key", "b")
    assert until(lambda: len(told) == 2)
    watcher.guard(True); watcher.guard(False); watcher.guard(False)
    watcher.close(); watcher.close()
    assert registered() == 0
    watcher._on_user = lambda kind: told.append((0, kind))          # and it can be started again
    watcher.guard(True)
    user("key", "c")
    assert until(lambda: len(told) == 3)


def test_how_much_a_fast_mouse_costs(scene, window):
    d, watcher, told, summoned = scene
    watcher.guard(True)
    raw = watcher._raw
    raw.header.dwType, raw.header.hDevice, raw.data.mouse.lLastX = 0, 5, 3
    started = time.perf_counter()
    for _ in range(2000):
        user32.GetRawInputData(0, 0x10000003, ctypes.byref(raw), ctypes.byref(watcher._raw_size), 24)
        watcher._is_ours(1.0, 5, 0)
    print(f"\n{1000 * (time.perf_counter() - started) / 2:.0f} microseconds an event")
