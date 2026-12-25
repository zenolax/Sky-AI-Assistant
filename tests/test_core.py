import json
import threading
import time

import pytest

from sky.config import Settings
from sky.contracts import Interrupted, Rect, Screen, Stopped, changed
from sky.control import Control


def test_grid_and_pixels_round_trip_on_a_left_hand_monitor():
    s = Screen(None, monitor=Rect(-1920, 0, 0, 1080))
    assert s.to_pixels(0, 0) == (-1920, 0)
    assert s.to_pixels(1000, 1000) == (-1, 1079)
    assert s.to_pixels(5000, -5) == (-1, 0)
    x, y = s.to_pixels(250, 750)
    assert s.to_grid(x, y) == (250, 750)


def test_changed_ignores_a_blinking_cursor():
    a = bytes(14400)
    assert not changed(a, a)
    b = bytearray(a); b[100] = b[260] = 90
    assert not changed(a, bytes(b))
    b[420] = 90
    assert changed(a, bytes(b))
    assert changed(b"", a)


def test_pause_steer_resume():
    c = Control(); c.begin(); c.pause()
    with pytest.raises(Interrupted): c.check()
    done = threading.Event()
    threading.Thread(target=lambda: (c.wait_while_paused(), done.set()), daemon=True).start()
    time.sleep(0.05); assert not done.is_set()
    c.steer("use Chrome instead")
    assert done.wait(1)
    c.check()
    assert c.take_steering() == ["use Chrome instead"] and c.take_steering() == []


def test_stop_wins_over_resume_and_unblocks_a_pause():
    c = Control(); c.begin(); c.pause()
    got = []
    def wait():
        try: c.wait_while_paused()
        except Stopped: got.append("stopped")
    t = threading.Thread(target=wait); t.start(); c.stop(); t.join(1)
    assert got == ["stopped"]
    c.resume()
    with pytest.raises(Interrupted): c.check()


def test_stop_and_pause_do_nothing_when_idle():
    c = Control(); c.stop(); c.pause(); c.begin(); c.check()
    c.end(); c.stop(); c.begin(); c.check()


def test_settings_survive_garbage(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{not json"); assert Settings.load(p) == Settings()
    p.write_text("[1,2]"); assert Settings.load(p) == Settings()
    p.write_text(json.dumps({"ask_before": "nothing", "max_steps": "lots", "orb_x": 7, "hotkey": "ctrl+alt+f", "zzz": 1}))
    s = Settings.load(p)
    assert (s.ask_before, s.max_steps, s.orb_x, s.hotkey) == ("worst", 40, 1.0, "ctrl+alt+f")


def test_key_is_never_saved_in_the_clear(tmp_path):
    p = tmp_path / "settings.json"
    Settings(brain_key="sk-secret").save(p)
    assert "sk-secret" not in p.read_text()
