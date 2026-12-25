"""The bar among real windows: what a click hits, what is in front of what, and that it leaves when somebody clicks elsewhere."""
import ctypes
import sys
import threading
import time
from ctypes import wintypes

import pytest

sys.path.insert(0, __file__.rsplit("tests", 1)[0])
from sky.hands import windows

windows.make_dpi_aware()
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

from sky.contracts import Mood
from sky.face import winlook
from sky.face.pill import Button, Card, Pill
from sky.face.tray import Menu
from tests.win.hands_common import TestWindow

user = ctypes.windll.user32
user.WindowFromPoint.argtypes, user.WindowFromPoint.restype = [wintypes.POINT], ctypes.c_void_p
user.GetAncestor.argtypes, user.GetAncestor.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
FIELD = Card(field="What should I do?", mic=True, close=True)


@pytest.fixture(scope="module")
def qt():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def below():
    """Another program's window, right under the bar."""
    window = TestWindow(140, 0)
    yield window
    window.close()


@pytest.fixture
def pill(qt, below):
    p = Pill()
    p.log = []
    for name in ("away", "opened", "dismissed"):
        getattr(p, name).connect(lambda n=name: p.log.append(n))
    p.pressed.connect(p.log.append)
    p.place(QRect(0, 0, 1280, 720), .5)
    point(600, 600)
    p.show()
    winlook.never_activate(p, True)
    windows.focus(below.handle)
    go(qt, .6)
    yield p
    p.close()


def go(qt, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qt.processEvents()
        time.sleep(.002)


def point(x, y):
    user.SetCursorPos(x, y)


def click(qt, x, y, button=2):
    point(x, y)
    go(qt, .2)
    user.mouse_event(button, 0, 0, 0, 0)
    go(qt, .08)
    user.mouse_event(button * 2, 0, 0, 0, 0)
    go(qt, .2)


def open_bar(qt, pill):
    """Like the app does it: the bar takes the keyboard."""
    winlook.never_activate(pill, False)
    pill.show_card(FIELD)
    pill.raise_()
    for _ in range(4):                                      # Wine without a window manager needs to be asked more than once
        pill.activateWindow()
        go(qt, .3)
        threading.Thread(target=windows.focus, args=(int(pill.winId()),)).start()
        go(qt, 1)
        if pill.isActiveWindow():
            break
    assert pill.isActiveWindow()
    pill.log.clear()


def at(x, y):
    """The window that a click there would hit."""
    return user.GetAncestor(user.WindowFromPoint(wintypes.POINT(x, y)), 2)


def test_the_cloud_opens_and_a_click_elsewhere_closes(qt, below, pill):
    assert at(640, 25) == below.handle                      # nobody is near
    pill.opened.connect(lambda: open_bar_now.append(1) or pill.show_card(FIELD))
    open_bar_now = []
    click(qt, 640, 25)
    go(qt, .8)
    assert open_bar_now == [1] and pill.log == ["opened"]   # the click that opened it isn't one that closes it
    pill.log.clear()
    open_bar(qt, pill)
    click(qt, 500, 25)                                      # into the field
    assert pill.log == []
    click(qt, 300, 500)
    assert pill.log[0] == "away"


def test_a_dancer_is_only_in_the_way_where_it_is(qt, below, pill):
    from sky.voice.music import Pulse
    music = type("Song", (), {"pulse": lambda self, now: Pulse(now * 2, .9, .9, 0, (.8,) * 9, 2.0)})()
    pill.poked.connect(lambda: pill.log.append("poked") or pill.dance(None))
    pill.dance(music)
    go(qt, 1.5)
    ball = lambda: pill.mapToGlobal((pill._dancer.body().center() + pill._stage()).toPoint())
    begun, frames, paint = time.monotonic(), [], pill.paintEvent
    pill.paintEvent = lambda e: (frames.append(1), paint(e))
    go(qt, 1)
    print(f"{len(frames) / (time.monotonic() - begun):.0f} pictures a second")
    for spot, ours in ((lambda: (640 + 120, 160), False), (lambda: (640, 172), False), (lambda: (ball().x(), ball().y()), True)):
        point(*spot())
        go(qt, .1)
        point(*spot())                                      # it doesn't wait
        go(qt, .06)
        assert (at(*spot()) == int(pill.winId())) is ours, spot()
    click(qt, ball().x(), ball().y())
    assert pill.log == ["poked"]
    go(qt, 2)
    assert not pill._dancer.out and at(640, 120) == below.handle


def test_another_window_in_front_means_moving_on(qt, below, pill):
    open_bar(qt, pill)
    windows.focus(below.handle)
    go(qt, .8)
    assert pill.log == ["away"]


def test_the_x_and_the_microphone(qt, below, pill):
    open_bar(qt, pill)
    right = round(pill.x() + pill.capsule().right())
    click(qt, right - 26, 27)
    click(qt, right - 62, 27)
    assert pill.log == ["close", "mic"]


def test_the_settings_can_be_moved(qt):
    """Windows takes no picture from a window that has another size than the picture. Moving it once made it bigger than Qt thinks,
    and from then on it stood still."""
    from tests.test_face import Owner
    from sky.face.settings import SettingsWindow
    from sky.face.widgets import words
    window = SettingsWindow(Owner())
    window.refresh = lambda: None
    window.present()
    for i in range(window.pages.count()):
        window.go(i)
        window.move(100 + 20 * i, 40 + 10 * i)
        if i == window.pages.count() - 1:
            for n in range(11):
                window.results.addWidget(words(f"Check {n}: " + "this is why. " * 9, 13, False, False, True))
        go(qt, .2)
        window.move(90 + 20 * i, 45 + 10 * i)
        go(qt, .1)
        r = wintypes.RECT()
        user.GetWindowRect(ctypes.c_void_p(int(window.winId())), ctypes.byref(r))
        assert (r.right - r.left, r.bottom - r.top) == (window.width(), window.height()) == (780 + 48, 640 + 48), window._names[i]
    window.close()


def test_the_shadow_catches_nothing(qt, below, pill):
    """Whoever clicks right below the bar means the program there."""
    pill.show_card(Card(Mood.DONE, "Done"))
    go(qt, .8)
    before = len(below.events("clicked"))
    point(640, 66)
    go(qt, .3)
    assert at(640, 66) == below.handle
    point(640, 27)
    go(qt, .3)
    assert at(640, 27) == int(pill.winId())
    pill.let_through(True)                                  # while the agent works
    go(qt, .1)
    assert at(640, 27) == below.handle and len(below.events("clicked")) == before


def in_front(qt, width, height, flags=Qt.WindowType.Tool):
    w = QWidget(None, flags | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
    w.setGeometry(640 - width // 2, 0, width, height)
    w.show()
    w.raise_()
    go(qt, .3)
    return w


def test_it_climbs_over_big_windows_but_never_over_menus(qt, below, pill):
    pill.show_card(FIELD)
    go(qt, .6)
    point(640, 27)
    go(qt, .2)
    menu = in_front(qt, 260, 420)
    assert at(640, 27) == int(menu.winId())
    assert not winlook.keep_on_top(pill) and at(640, 27) == int(menu.winId())
    menu.close()
    video = in_front(qt, 1280, 700)
    assert at(640, 27) == int(video.winId())
    assert winlook.keep_on_top(pill)
    go(qt, .2)
    assert at(640, 27) == int(pill.winId())
    menu = in_front(qt, 260, 420)                           # and a menu that opens after that is in front again
    assert not winlook.keep_on_top(pill) and at(640, 27) == int(menu.winId())
    menu.close()
    video.close()


def test_the_right_click_menu_is_in_front_and_leaves_with_a_click(qt, below, pill):
    from types import SimpleNamespace as N
    calls = []
    app = N(pill=pill, settings=N(ears=True, wake=True, see_settings=0), staying=False, music=None, dictation=None, busy=False,
            **{n: lambda *a, n=n: calls.append(n) for n in ("summon", "wake_up", "stay", "dance", "dictate", "open_settings", "quit")})
    menu = Menu(app)
    pill.menu.connect(menu.open)
    open_bar(qt, pill)
    pill.field.setText("some words")
    pill.field.selectAll()
    click(qt, 560, 27, 8)                                   # 8 = the right button goes down
    go(qt, .4)
    assert menu.isVisible() and pill.log == []
    names = [a.text() for a in menu.actions() if a.isVisible() and a.text()]
    assert names == ["Cut", "Copy", "Paste", "Listen for “Sky”", "Keep listening", "Dance", "Take dictation", "Settings", "Quit"]
    g = menu.geometry()
    assert at(g.center().x(), g.top() + 20) == int(menu.winId())
    winlook.keep_on_top(pill)
    assert at(g.center().x(), g.top() + 20) == int(menu.winId())
    click(qt, 300, 600)
    assert not menu.isVisible() and calls == [] and pill.log[0] == "away"      # one click puts both away
    pill.log.clear()
    pill.show_card(Card())
    go(qt, .6)
    click(qt, 640, 25, 8)                                   # on the cloud
    go(qt, .4)
    assert [a.text() for a in menu.actions() if a.isVisible() and a.text()] == ["Ask for something", *names[3:]]
    settings = next(a for a in menu.actions() if a.text() == "Settings")
    spot = menu.mapToGlobal(menu.actionGeometry(settings).center())
    click(qt, spot.x(), spot.y())
    assert calls == ["open_settings"] and not menu.isVisible() and "away" not in pill.log
