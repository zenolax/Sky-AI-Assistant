"""The look: everything fits, nothing overlaps, and drawing is quick enough for an idle corner of the screen."""
import logging
import os
import random
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
import numpy as np
from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from sky.config import Settings
from sky.contracts import Mood, Rect
from sky.face.ball import Ball, Look
from sky.face.pill import CANVAS_H, CANVAS_W, Button, Card, Pill
from sky.face.theme import PRESETS, SKINS, Spring, moods

LONG = "I looked everywhere, twice, and behind the couch. " * 12
YES_NO = (Button("0", "Send it", True), Button("1", "Don't"))
CARDS = [Card(), Card(field="What should I do?", mic=True), Card(Mood.THINKING, "Thinking", "Esc stops me"), Card(Mood.DONE, LONG),
         Card(Mood.DONE, LONG, buttons=(Button("0", "Copy"),)), Card(Mood.ASKING, "Press Send?", "To someone", LONG, YES_NO),
         Card(Mood.ASKING, "Press Send?", "", "hi", YES_NO), Card(Mood.ASKING, LONG, field="Your answer", mic=True),
         Card(Mood.ERROR, "x" * 400), Card(Mood.DONE, "line one\nline two\n\nline four"), Card(Mood.PAUSED, "You've got the wheel", buttons=YES_NO),
         Card(Mood.ASKING, "你好，要发送吗？", "🎉", "Zażółć gęślą jaźń " * 9, YES_NO), Card(Mood.LOADING, "Growing ears", "3%", progress=.03)]
COPY = (Button("copy", "Copy", icon="copy"),)
CARDS += [replace(c, close=True) for c in CARDS if c != Card()] + [
    Card(Mood.DONE, LONG, buttons=COPY, close=True), Card(Mood.DONE, "Short enough for one line", "2 steps", buttons=COPY, close=True),
    Card(Mood.ASKING, "Press Send?", "To someone", LONG, (*COPY, *YES_NO), hint="or say “Send it”", close=True),
    Card(Mood.LISTENING, field="Listening…", mic=True, close=True), Card(Mood.ASKING, "One", field="Your answer", mic=True, close=True),
    Card(Mood.THINKING, "Open Discord", esc=True), Card(Mood.ACTING, "Typing", note="Step 12", esc=True), Card(Mood.ACTING, LONG, note="Step 3", esc=True),
    Card(field="What should I do?", mic=True, close=True, buttons=(Button("stay", "Keep listening", icon="stay"),))]


@pytest.fixture(scope="module")
def qt():
    app = QApplication.instance() or QApplication([])
    for left_over in app.topLevelWidgets():
        left_over.hide()                    # from other tests, and they keep moving
    yield app


@pytest.mark.parametrize("card", CARDS, ids=range(len(CARDS)))
@pytest.mark.parametrize("where, attached", [(0.0, True), (0.5, False), (0.5, True), (1.0, True), (1.0, False)])
def test_every_card_fits(qt, card, where, attached):
    pill = Pill()
    pill.attached = attached
    pill.place(QRect(0, 0, 1280, 720), where)
    pill.show_card(card)
    pill._timer.stop()
    for _ in range(150):
        pill.advance(1 / 60)
    canvas, cap = QRectF(0, 0, CANVAS_W, CANVAS_H), pill.capsule()
    if card != Card():
        assert canvas.contains(cap) and pill.text_alpha == 1
        lay = pill._layout(card)
        inside = QRectF(0, 0, lay.w, lay.h)
        parts = [r for r in (lay.title, lay.note, lay.body, lay.field, lay.mic, *lay.buttons) if r.width() > 0]
        for i, a in enumerate(parts):
            assert inside.contains(a), a
            for b in parts[i + 1:]:
                assert not a.adjusted(1, 1, -1, -1).intersects(b), (a, b)
    assert pill.x() >= 0 and pill.x() + pill.width() <= 1280
    pill.grab()
    pill.close()


@pytest.mark.parametrize("rest_as, attached", [("cloud", True), ("waves", False), ("nothing", True)])
def test_nothing_is_ever_left_behind(qt, monkeypatch, rest_as, attached):
    """Only the part that changed gets repainted. What was drawn outside of it stayed on the screen: half a microphone,
    floating where the bar had been. So after any change, the screen has to look like a full repaint would."""
    dice, pill = random.Random(5), Pill()
    monkeypatch.setattr(pill, "_run", lambda: None)
    pill.wear(rest_as, attached, 0, 0, 0)
    pill.place(QRect(0, 0, 800, 800), .5)
    pill.show()
    pill.field.setCursorPosition(0)
    ask = Card(mood=Mood.IDLE, field="What should I do?", mic=True)
    cards = [ask, Card(), ask, Card(mood=Mood.THINKING, title="Thinking"), Card(), Card(mood=Mood.LISTENING, field="Listening", mic=True), Card()]
    cards += [dice.choice([*CARDS, ask, Card()]) for _ in range(40)]
    for n, card in enumerate(cards):
        pill.show_card(card)
        for _ in range(dice.choice((2, 5, 9, 14, 60))):
            pill.advance(1 / 60)
            qt.processEvents()
        if pill.field.isVisible():
            continue                                        # its cursor blinks whenever it likes
        seen = qt.primaryScreen().grabWindow(pill.winId()).toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        whole = QImage(seen.size(), QImage.Format.Format_ARGB32_Premultiplied)
        whole.fill(0)
        pill.render(whole, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        a, b = (np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.width(), 4).astype(int) for im in (seen, whole))
        off = (abs(a - b) > 24).any(2)
        ys, xs = np.where(off)
        assert off.sum() < 12, f"change {n}: {off.sum()} pixels left over around {xs.mean():.0f},{ys.mean():.0f}"
    pill.close()


class Owner(QObject):
    """As much of the app as the settings need."""
    dressed, replied = Signal(), Signal()
    backdrop, staying = None, False

    def __init__(self, **settings):
        super().__init__()
        self.settings, self.asked = Settings(ears=True, **settings), []
        self.mouth = SimpleNamespace(say=lambda text: None, natural=SimpleNamespace(possible=False, installed=lambda: False))

    def apply(self, new):
        self.settings = new
        self.dressed.emit()
        return ""

    def try_on(self, **changes):
        self.settings = replace(self.settings, **changes)
        self.dressed.emit()

    def __getattr__(self, name):
        return lambda *a, **k: self.asked.append(name)


def test_every_page_of_the_settings_has_room_for_what_is_on_it(qt):
    """One page was 11 pixels too long for the window. Whoever moved the window then got a bigger one, whose picture stood still."""
    from sky.face.settings import SettingsWindow
    from sky.face.widgets import words
    plan = "All that you do with Claude counts in these, not just me. The 5 hours start over at 12:40 PM, the week on Wednesday."
    for brain, more in (("claude", {}), ("local", {"brain_url": "https://x"}), ("key", {"brain_service": "other", "service_url": "https://y"})):
        window = SettingsWindow(Owner(brain=brain, talk_back="when_spoken_to", **more))
        window.refresh = lambda: None
        window._show_brain_rows()
        assert [row.isHidden() for row in (window.used, window.service_row, window.address_row, window.key_row, window.models_row)] == {
            "claude": [False, True, True, True, True], "local": [True, True, False, False, False], "key": [True, False, False, False, False]}[brain]
        window.renews.setText(plan)
        window.plan_row.setVisible(brain == "claude")
        window.show()
        assert not window.hasHeightForWidth(), "that lets Qt change its size"
        for i in range(window.pages.count()):
            window.go(i)
            qt.processEvents()
            page, room = window.pages.widget(i).widget(), window.pages.size()
            needs = page.layout().totalMinimumHeightForWidth(room.width())
            assert needs <= room.height(), f"{window._names[i]} with {brain}: {needs} of {room.height()}"
        for n in range(11):                     # everything is broken, and there is a lot to say about it
            window.results.addWidget(words(f"✕   Check {n}: " + "it doesn't work and this is why. " * 5, 13, False, False, True))
        for _ in range(3):
            qt.processEvents()
        assert window.layout().totalMinimumHeightForWidth(window.width()) <= window.height() == 640 + 48
        first, last = (window.results.itemAt(i).widget() for i in (0, 10))
        assert first.height() >= first.heightForWidth(first.width()) and last.geometry().bottom() > last.parentWidget().parentWidget().height(), "it scrolls"
        window.close()


def test_the_settings_on_a_small_screen(qt, monkeypatch):
    from PySide6.QtGui import QScreen
    from sky.face import settings as module
    monkeypatch.setattr(QScreen, "availableGeometry", lambda self: QRect(0, 0, 1366, 500))
    window = module.SettingsWindow(Owner(brain="claude"))
    window.refresh = lambda: None
    window.present("Looks")
    qt.processEvents()
    last, page = window._tabs[-1], window.pages.currentWidget()
    assert window.height() == 484 + 48 and last.geometry().bottom() <= 24 + 484 and last.height() == 29
    assert page.widget().height() > page.height() and page.verticalScrollBar().maximum() > 0, "what doesn't fit scrolls"
    window.grab()
    window.close()


def test_picking_a_service_and_its_key(qt):
    from sky.face.settings import SettingsWindow
    owner = Owner(brain="key")
    window = SettingsWindow(owner)
    window.refresh = window._show_brain_rows
    window.show()
    window.key.setText(" sk-1 ")
    window.key.editingFinished.emit()
    assert owner.settings.key == "sk-1"
    window.service.setCurrentIndex(1)
    window.service.activated.emit(1)
    assert owner.settings.brain_service == "google" and owner.settings.key == "" and window.key.text() == ""
    window._show_models([SimpleNamespace(model=f"models/{n}", label=label, can_see=see) for n, label, see in (("a", "A", True), ("b", "Same", False), ("c", "Same", True))])
    assert [window.models.itemText(i) for i in range(4)] == ["Pick one for me", "A", "models/b, no pictures", "models/c"]
    window.models.setCurrentIndex(1)
    window.models.activated.emit(1)
    assert owner.settings.brain_model == "models/a"
    window.which.pick(2)
    assert owner.settings.brain == "local" and window.key_row.isHidden() and "Free, private" in window.brain_row.findChildren(QLabel)[1].text()
    window.close()


def test_reminders_and_routines_have_pages(qt, monkeypatch, tmp_path):
    from sky import config, reminders, routines
    from sky.face.settings import SettingsWindow
    from sky.face.widgets import Picture, Thing
    monkeypatch.setattr(config, "HOME", tmp_path)
    window = SettingsWindow(Owner())
    window.refresh = lambda: None
    window.present("Reminders")
    for text in ("in 10 minutes to check the oven", "timer 5 minutes", "every weekday at 9 to stand up"):
        window.plan.setText(text)
        window.plan.returnPressed.emit()
    rows = [window.due.itemAt(i).widget() for i in range(window.due.count())]
    assert all(isinstance(row, Thing) for row in rows)
    assert [[label.text() for label in row.findChildren(QLabel)] for row in rows][:2] == [["Timer", "5:00 left"], ["Check the oven", rows[1].findChildren(QLabel)[1].text()]]
    assert len(rows) == 3 and window.toast.text().startswith("I'll remind you every weekday at 9:00")
    window.plan.setText("sometime soon")
    window.plan.returnPressed.emit()
    assert "I don't get when that is" in window.toast.text() and window.plan.text() == "sometime soon"
    rows[0].findChild(Picture).click()
    assert [due.kind for due in reminders.pending()] == ["reminder", "reminder"]
    window.go(window._names.index("Routines"))
    window.steps.setPlainText("game time: open Discord, open Steam\nnothing here")
    window._keep_routines()
    assert [each.phrase for each in routines.every()] == ["game time"] and window.toast.text() == "“nothing here” still needs a colon and something to do."
    routines.carry_out(routines.understand("when I say bedtime, lock the PC"))              # it learns something while the page is open
    window.steps.setPlainText("game time: open Discord")
    window._keep_routines()
    assert [each.phrase for each in routines.every()] == ["game time", "bedtime"], "and that is still there"
    window._stepped.stop()
    routines.carry_out(routines.understand("when I say movie night, dim the lights"))
    window._another_reply()
    assert "movie night" in window.steps.toPlainText()
    window.hide()
    assert not window._each_second.isActive()


def test_ideas_to_click_on(qt):
    from sky.face.settings import SettingsWindow
    from sky.face.widgets import Idea
    owner, tried = Owner(), []
    owner.suggest = tried.append
    window = SettingsWindow(owner)
    window.refresh = lambda: None
    window.present("What I can do")
    ideas = window.findChildren(Idea)
    assert len(ideas) > 20 and "set a timer for 10 minutes" in [idea.text() for idea in ideas]
    ideas[0].click()
    assert tried == ["open Spotify"] and not window.isVisible()


def test_every_switch_and_choice_in_the_settings_does_something(qt):
    """The switches flipped nicely and changed nothing: a crash in the log was all that came of it."""
    from sky.face.settings import SettingsWindow
    from sky.face.widgets import Choice, Slider, Switch
    owner = Owner()
    window = SettingsWindow(owner)
    window.refresh = lambda: None
    window._shortcut = lambda job, done="": owner.asked.append("shortcut")
    window.show()
    switches, choices = window.findChildren(Switch), window.findChildren(Choice)
    sliders = window.findChildren(Slider)
    assert len(switches) >= 6 and len(choices) >= 6 and len(sliders) == 9
    for page in range(window.pages.count()):
        window.go(page)
        qt.processEvents()
        for switch in switches:
            if switch.isVisible():
                before, asked = owner.settings, len(owner.asked)
                QTest.mouseClick(switch, Qt.MouseButton.LeftButton)
                assert owner.settings != before or len(owner.asked) > asked, switch.accessibleName()
        for choice in choices:
            if choice.isVisible():
                values = set()
                for x in range(10, choice.width(), 20):
                    QTest.mouseClick(choice, Qt.MouseButton.LeftButton, pos=QPoint(x, choice.height() // 2))
                    values.add(repr(owner.settings))
                assert len(values) >= 2, choice.accessibleName()
        for slider in sliders:
            if slider.isVisible():
                values = set()
                for x in (slider.width() // 4, slider.width() // 2, slider.width() - 5):
                    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(x, slider.height() // 2))
                    values.add(repr(owner.settings))
                assert len(values) == 3, slider.accessibleName()
                QTest.keyClick(slider, Qt.Key.Key_Left)
                assert repr(owner.settings) not in values, slider.accessibleName()
        if (swatches := window.swatches).isVisible():
            values = set()
            for i in range(len(PRESETS)):
                QTest.mouseClick(swatches, Qt.MouseButton.LeftButton, pos=QPoint(round((i + .5) * swatches.STEP), 18))
                values.add((owner.settings.hue, owner.settings.vivid))
                assert (window.hue.value, window.vivid.value) == (owner.settings.hue, owner.settings.vivid)
            assert len(values) == len(PRESETS)
        assert not window.grab().isNull()
    window.close()


def test_what_qt_complains_about_is_in_the_log_once(qt, caplog):
    """A window that could not be painted any more said so with every picture, but only where nobody could read it."""
    from PySide6.QtCore import qDebug, qInstallMessageHandler, qWarning
    from sky.__main__ import hear_qt
    hear_qt(logging.getLogger("sky"))
    try:
        for n in range(3):
            qWarning(f"UpdateLayeredWindowIndirect failed for size=(828x{n})")
        qDebug("nothing of interest")
    finally:
        qInstallMessageHandler(None)
    assert caplog.text.count("UpdateLayered") == 1 and "nothing" not in caplog.text


def test_a_small_monitor_still_works(qt):
    pill = Pill()
    pill.place(QRect(-640, 0, 640, 480), 1.0)
    pill.show_card(CARDS[5])
    pill._timer.stop()
    pill.advance(.02)
    pill.close()


def test_the_ball_is_quick(qt):
    ball, look = Ball(66), Look()
    begun = time.perf_counter()
    for i in range(40):
        ball.draw(look, i * .02)
    assert (time.perf_counter() - begun) / 40 < .02


def test_the_ball_never_draws_garbage():
    for look in (Look(level=0), Look(level=1), Look(squash=.24, wave=1.3, swirl=1), Look(left=0, right=0), Look(happy=1), Look(dizzy=1, tilt=.3)):
        a = Ball(90).draw(look, 3.0)
        assert a.shape == (90, 90, 4) and (a[..., :3].max(-1) <= a[..., 3]).all() and a[45, 45, 3] == 255 and a[0, 0, 3] <= 2


def test_springs_arrive():
    for bounce in (0, .2, .7):
        s = Spring(0, 14, bounce)
        s.target = 10
        for _ in range(400):
            s.step(1 / 60)
        assert s.still and s.value == 10


def test_pixels_there_and_back(qt):
    from sky.face.screens import to_logical, to_physical
    screen = qt.primaryScreen()
    r = to_physical(QRectF(10, 20, 30, 40), screen)
    back = to_logical(r)
    assert isinstance(r, Rect) and (back.x(), back.y(), back.width(), back.height()) == (10, 20, 30, 40)


def test_every_colour_has_moods_that_can_be_told_apart():
    """Whatever somebody picks: listening is lighter and further towards green or yellow, right is green, wrong is red, and a
    question never looks like either of them."""
    def hue(rgb):
        import colorsys
        return colorsys.rgb_to_hsv(*rgb)[0] * 360

    def apart(a, b):
        return abs((hue(a) - hue(b) + 180) % 360 - 180)

    for angle in range(0, 360, 3):
        m = moods(angle)
        tops = {k: s.top for k, s in m.items()}
        assert all(0 <= c <= 1 for s in m.values() for c in (*s.top, *s.deep))
        assert apart(tops[Mood.LISTENING], tops[Mood.IDLE]) > 12, angle
        assert apart(tops[Mood.THINKING], tops[Mood.IDLE]) > 25, angle
        assert apart(tops[Mood.ASKING], tops[Mood.ERROR]) > 12 and apart(tops[Mood.ASKING], tops[Mood.DONE]) > 20, angle
        assert 90 < hue(tops[Mood.DONE]) < 170 and apart(tops[Mood.ERROR], (1, 0, 0)) < 45, angle
    assert 90 < hue(moods(205)[Mood.LISTENING].top) < 150            # blue turns green to listen
    assert 45 < hue(moods(55)[Mood.LISTENING].top) < 65              # orange turns yellow
    assert SKINS[Mood.IDLE].top == pytest.approx((.30, .93, 1.00))


def test_a_click_somewhere_else_is_noticed(qt, monkeypatch):
    from sky.face import pill as module
    pill, gone, down, at = Pill(), [], [False], [QPoint(400, 20)]
    monkeypatch.setattr(module.winlook, "mouse_down", lambda: down[0])
    monkeypatch.setattr(module.QCursor, "pos", lambda: at[0])
    pill.away.connect(lambda: gone.append(1))
    pill.place(QRect(0, 0, 800, 800), .5)
    down[0] = True
    pill.show_card(CARDS[1])                    # the click that opened it doesn't count
    pill._timer.stop()
    pill._watch_clicks()
    assert not gone
    for spot, counts in ((QPoint(400, 20), 0), (QPoint(400, 300), 1), (QPoint(3, 20), 2)):
        down[0] = False
        pill._watch_clicks()
        at[0], down[0] = spot, True
        pill._watch_clicks()
        pill._watch_clicks()                    # still the same click
        assert len(gone) == counts, spot
    pill.show_card(Card())
    down[0] = False
    pill._watch_clicks()
    down[0] = True
    pill._watch_clicks()
    assert len(gone) == 2                       # nothing is open, so there is nothing to put away
    pill._timer.stop()
    pill.close()


def test_clicks_pass_through_everything_but_what_can_be_seen(qt, monkeypatch):
    from sky.face import pill as module
    pill, through, at = Pill(), [], [QPoint(400, 20)]
    monkeypatch.setattr(module.winlook, "click_through", lambda _w, on: through.append(on))
    monkeypatch.setattr(module.QCursor, "pos", lambda: at[0])
    pill.place(QRect(0, 0, 800, 800), .5)
    pill.show_card(CARDS[1])
    pill._timer.stop()
    for _ in range(90):
        pill.advance(1 / 60)
    for spot, falls in ((QPoint(400, 20), False), (QPoint(400, 80), True), (QPoint(400, 40), False)):       # the bar, its shadow, the bar
        at[0] = spot
        pill._feel()
        assert through[-1] is falls, spot
    pill.let_through(True)                      # the agent works the mouse, so even the bar doesn't catch it
    assert through[-1] is True
    pill.let_through(False)
    assert through[-1] is False
    pill.close()


def test_the_eyes_move_smoothly(qt, monkeypatch):
    """It drew twelve pictures a second while the mouse was moving."""
    from sky.face import pill as module
    pill, at = Pill(), [QPoint(100, 500)]
    monkeypatch.setattr(module.QCursor, "pos", lambda: at[0])
    pill.place(QRect(0, 0, 800, 800), .5)
    pill.show()
    begun, seen = time.perf_counter(), []
    advance = pill.advance
    monkeypatch.setattr(pill, "advance", lambda dt: (seen.append(pill.look.look_x), advance(dt)))
    while (now := time.perf_counter() - begun) < 1.2:
        at[0] = QPoint(100 + round(now * 500), 500)
        qt.processEvents()
        time.sleep(.001)
    assert len(seen) > 36, len(seen)
    steps = np.abs(np.diff(seen))
    assert steps.max() < .16, steps.max()
    pill.close()


def test_clear_glass_stays_dark_enough_to_read():
    from sky.face.glass import frost, needed
    white, black = np.full((40, 200, 4), 250, np.uint8), np.full((40, 200, 4), 12, np.uint8)
    assert needed(black) < .1 and .5 < needed(white) <= .6
    assert needed(np.concatenate([black, white], 1)) > .5               # half of the words stand on white
    smeared = frost(np.concatenate([black, white], 1))
    assert smeared.shape == (40, 400, 4) and 12 < smeared[20, 200, 0] < 250 and (smeared[..., 3] == 255).all()


class Eye:
    """Sees a monitor of 1280 by 720 with whatever is in `dots`."""
    tired, patience, took = False, 1.0, 0.001

    def __init__(self, monitor): self.monitor, self.dots, self.news, self.closed = monitor, np.full((45, 80, 4), 40, np.uint8), [1], False
    def close(self): self.closed = True

    def look(self, spots, patience):
        if self.news:
            what = self.news.pop(0)
            if what == "lost":
                raise OSError("somebody locked the screen")
            return self.dots.copy(), self.monitor
        time.sleep(.004)


def test_the_glass_shows_what_is_behind_it_as_soon_as_it_changes(qt, monkeypatch):
    from sky.face import glass
    eyes, seen = [], [False]
    monkeypatch.setattr(glass, "_open", lambda monitor, before: eyes.append(Eye(monitor)) or eyes[-1])
    monkeypatch.setattr(glass, "LINGER", .1)
    back, told = glass.Backdrop(), []
    back.changed.connect(lambda: told.append(time.monotonic()))

    def until(what):
        end = time.monotonic() + 3
        while not what():
            assert time.monotonic() < end, "it never happened"
            qt.processEvents(), time.sleep(.002)

    class Pane(QWidget):
        least = None
        def paintEvent(self, _e):
            p = QPainter(self)
            p.fillRect(self.rect(), QColor(255, 0, 255))
            self.least = back.paint(p, self, QRectF(self.rect()), *seen)
    pane = Pane()
    pane.setFixedSize(160, 64)
    screen = pane.screen().geometry()
    pane.move(screen.x() + 320, screen.y() + 160)
    pane.show()
    try:
        look = lambda: pane.grab().toImage().pixelColor(80, 32)
        look()
        until(lambda: eyes and told)
        eye = eyes[0]
        assert look().red() == 40 and pane.least == pytest.approx(.08)
        told.clear()
        eye.dots[:, :10] = 200                              # far away from the glass
        eye.news.append(1)
        until(lambda: not eye.news), time.sleep(.05), qt.processEvents()
        assert not told, "nobody has to paint for that"
        eye.dots[:] = 230
        eye.news.append(1)
        until(lambda: told)
        assert look().red() == 230 and pane.least > .5
        columns = np.arange(80, dtype=np.uint8) * 3
        eye.dots[:] = columns[None, :, None]
        told.clear(), eye.news.append(1)
        until(lambda: told)
        here = look().red()
        pane.move(pane.x() + 160, pane.y())
        assert look().red() > here + 20 and len(eyes) == 1 and not eye.news, "it moves, and shows the other place without looking again"
        eye.news.append("lost")
        until(lambda: eye.closed)
        assert look().red() > 0, "it keeps the last picture until there is a new one"
        until(lambda: len(eyes) == 2)
        seen[0], eye = True, eyes[1]                        # now the pictures show us as well
        look()
        x, y = ((pane.x() - screen.x()) * 80 // screen.width(), (pane.y() - screen.y()) * 45 // screen.height())
        eye.dots[:] = 90
        eye.dots[y:y + 64 * 45 // screen.height() + 1, x:x + 160 * 80 // screen.width() + 1] = 255
        eye.news.append(1)
        until(lambda: look().red() == 90)
        pane.move(pane.x() - 16, pane.y())                  # the next picture is older than that
        look()
        eye.news.append(1)
        until(lambda: not eye.news), time.sleep(.05), qt.processEvents()
        assert look().red() == 90
        back.watch(pane)
        until(lambda: not back._views)
    finally:
        back.close()
        pane.close()
        back._thread.join(3)


def test_glass_that_cannot_be_frosted_is_dark(qt):
    """What is behind it is sharp then, and words on words can't be read."""
    pill = Pill()
    pill.wear("waves", True, 1.0, 0, 0)
    pill.place(QRect(0, 0, 1920, 1080), .5)
    pill.show_card(Card(Mood.DONE, "Done"))
    pill._timer.stop()
    for _ in range(120):
        pill.advance(.016)
        image = QImage(pill.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        pill.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    cap = pill.capsule()
    assert image.pixelColor(round(cap.right() - 6), round(cap.center().y())).alphaF() > .75
    pill.close()


def test_glass_that_is_in_the_picture_itself_takes_its_light_from_around_it():
    """In a screen share they want to see us, so pictures of the screen show us, too."""
    from sky.face.glass import EDGE, without
    screen = np.full((67, 120, 4), 40, np.uint8)
    screen[:, 60:] = 200                                        # dark on the left, light on the right
    screen[16:40, 40:80] = 255                                  # and this is us
    screen[16 - EDGE:40 + EDGE, 40 - EDGE:40] = 0               # with a shadow
    seen = without(screen, Rect(1920, 0, 1920 + 1920, 67 * 16), [Rect(1920 + 640, 256, 1920 + 1280, 640)])
    inside = seen[16:40, 40:80, 0].astype(int)
    assert inside.min() >= 40 and inside.max() <= 200, "nothing of ourselves is left"
    assert inside[12, 0] < 70 and inside[12, -1] > 170 and (np.diff(inside[12]) >= -1).all(), "it goes from the one side to the other"
    assert (seen[:10] == screen[:10]).all() and (seen[:, 90:] == screen[:, 90:]).all()
    at_the_edge = without(screen, Rect(0, 0, 1920, 67 * 16), [Rect(600, -8, 1300, 90)])
    assert at_the_edge.shape == screen.shape and 40 <= at_the_edge[2, 50, 0] <= 200
    assert without(screen, Rect(0, 0, 1920, 67 * 16), [Rect(-900, 10, -300, 90)]) is screen, "that is on another monitor"
    assert without(screen, Rect(0, 0, 1920, 67 * 16), [Rect(0, 0, 1920, 1080)]) is screen, "there is nothing around it"


def test_the_wave_says_the_same_as_the_face():
    from sky.contracts import Mood
    from sky.face import wave
    looks = {mood: [tuple(round(h, 2) for h in wave.heights(mood, t / 9, .8, .5)) for t in range(60)] for mood in Mood}
    assert all(.1 < h <= 1 for each in looks.values() for heights in each for h in heights)
    assert max(map(max, looks[Mood.LISTENING])) > .8 > max(map(max, looks[Mood.IDLE])), "loud when somebody talks"
    assert {heights.index(max(heights)) for heights in looks[Mood.THINKING]} == {0, 1, 2, 3, 4}, "it wanders"
    assert [h > .2 for h in looks[Mood.LOADING][0]] == [True, True, True, False, False] and len(set(looks[Mood.PAUSED])) == 1


def test_small_icons_are_sharp(qt):
    from sky.face import wave
    for px in (16, 20, 24, 32):
        image = wave.small(px, (.4, .8, 1), (.1, .3, .9))
        columns = [max(image.pixelColor(x, y).alpha() for y in range(px)) for x in range(px)]
        assert columns.count(255) >= 10 and set(columns) <= {0, 255}, "no bar lies between two columns of dots"


def test_blank_lines_are_not_doubled(qt):
    from sky.face.pill import pages
    assert pages("are you on tonight?\n\nWindow: Discord") == ["are you on tonight?\n\nWindow: Discord"]


def test_the_results_of_the_checkup_can_be_copied(qt, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from sky import doctor
    from sky.face.settings import SettingsWindow
    window = SettingsWindow(Owner())
    window.refresh = lambda: None
    window.present("Check-up")
    monkeypatch.setattr(doctor, "run_checks", lambda settings, show, stop, hotkey: [show(doctor.Check("Eyes", True, "I see 12 buttons")), show(doctor.Check("Ears", False, "I hear nothing", "Plug one in"))])
    assert window.copy_checks.isHidden()
    window.run_checks.click()
    end = time.monotonic() + 3
    while window.copy_checks.isHidden() and time.monotonic() < end:
        qt.processEvents()
    window.copy_checks.click()
    text = QApplication.clipboard().text()
    assert text.startswith("Sky ") and "ok    Eyes: I see 12 buttons" in text and "WRONG Ears: I hear nothing" in text and "Plug one in" in text
    window.hide()
