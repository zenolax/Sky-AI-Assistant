"""What works without the interface, as far as that can be tried without Windows. The rest is in win/hands_direct.py."""
import os
import stat
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from sky.contracts import DesktopError, Interrupted, Rect
from sky.control import Control
from sky.hands import direct

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="a shell script plays PowerShell")


@pytest.fixture
def powershell(tmp_path):
    """A program that does what the test says instead of running the command. It keeps what it was given."""
    def make(script):
        path = tmp_path / "powershell"
        path.write_text(f'#!/bin/sh\nprintf %s "$5" > {tmp_path}/given\n{script}\n')
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)
    make.given = lambda: (tmp_path / "given").read_text()
    return make


def test_what_a_command_says(powershell):
    said, text = direct.run("Get-Date", Control(), powershell("printf 'one   \\r\\ntwo é\\r\\n\\r\\n'"))
    assert (said, text) == ("done", "What it said:\none\ntwo é") and "\nGet-Date\n" in powershell.given() and "UTF8" in powershell.given()
    assert direct.run("x", Control(), powershell("true")) == ("done, and it said nothing", "")
    said, text = direct.run("x", Control(), powershell("echo oh no >&2; exit 3"))
    assert said == "it ended with error 3" and "oh no" in text
    _, text = direct.run("x", Control(), powershell("head -c 300000 /dev/zero | tr '\\0' 'x'"))
    assert len(text) < direct.MOST_OUTPUT + 100 and "more characters]" in text
    with pytest.raises(DesktopError, match="wouldn't start"):
        direct.run("x", Control(), "/no/such/program")


def test_esc_ends_a_command_and_so_does_time(powershell, monkeypatch):
    control = Control()
    control.begin()
    threading.Timer(0.2, control.stop).start()
    began = time.monotonic()
    with pytest.raises(Interrupted):
        direct.run("x", control, powershell("exec sleep 30"))
    assert time.monotonic() - began < 1.5
    monkeypatch.setattr(direct, "PATIENCE", 0.2)
    with pytest.raises(DesktopError, match="still running after"):
        direct.run("x", Control(), powershell("exec sleep 30"))
    assert not os.popen("pgrep -fx 'sleep 30'").read().strip()


@pytest.mark.parametrize("now, to, level", [(50, "30", 30), (50, "+10", 60), (95, "+10", 100), (5, "-10", 0), (33.4, "+0", 33), (0, "100", 100)])
def test_levels_stay_between_0_and_100(now, to, level):
    assert direct.aim(now, to) == level


@pytest.mark.parametrize("said, program, yes", [("Spotify", "spotify.exe", True), ("spotify", "Spotify.exe", True), ("Google Chrome", "chrome.exe", True), ("Discord", "Discord.exe", True),
                                                ("VLC media player", "vlc.exe", True), ("Counter-Strike 2", "cs2.exe", False), ("music", "chrome.exe", False), ("Steam", "steamwebhelper.exe", True),
                                                ("", "chrome.exe", False), ("obs", "obs64.exe", False), ("me", "messenger.exe", False)])
def test_which_program_is_meant(said, program, yes):
    assert direct.fits(said, program) == yes


def test_places_for_a_window():
    area = Rect(0, 0, 1920, 1040)
    assert direct.place_for("left", area, (800, 600)) == Rect(0, 0, 960, 1040) and direct.place_for("right", area, (800, 600)) == Rect(960, 0, 1920, 1040)
    assert direct.place_for("top", area, (1, 1)) == Rect(0, 0, 1920, 520) and direct.place_for("bottom", area, (1, 1)) == Rect(0, 520, 1920, 1040)
    assert direct.place_for("center", area, (800, 600)) == Rect(560, 220, 1360, 820)
    assert direct.place_for("center", Rect(-1680, 0, 0, 1010), (5000, 5000)) == Rect(-1680, 0, 0, 1010)


def test_pausing_never_starts_the_music(monkeypatch):
    from sky.brain.actions import Set
    from sky.hands.desktop import WindowsDesktop
    pressed, desktop = [], object.__new__(WindowsDesktop)
    desktop._begin, desktop.hands = lambda acting=False: None, SimpleNamespace(press=pressed.append)
    monkeypatch.setattr(direct, "something_plays", lambda: False)
    assert desktop.direct(Set("music", "pause")) == ("nothing was playing", "") and not pressed
    monkeypatch.setattr(direct, "something_plays", lambda: True)
    assert desktop.direct(Set("music", "pause")) == ("paused", "") and pressed == ["playpause"]
