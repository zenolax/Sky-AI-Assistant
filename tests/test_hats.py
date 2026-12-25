"""Holidays, being stroked, and being easy on a battery."""
import os
import random
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QImage, QMouseEvent, QPainter, QRegion  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from sky.contracts import Mood  # noqa: E402
from sky.face import hats  # noqa: E402
from sky.face.pill import Card, Pill  # noqa: E402
from sky.voice import address  # noqa: E402


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("day, hat", [
    (date(2026, 12, 9), ""), (date(2026, 12, 10), "santa"), (date(2026, 12, 26), "santa"), (date(2026, 12, 27), ""), (date(2026, 12, 31), "party"), (date(2027, 1, 1), "party"), (date(2027, 1, 2), ""),
    (date(2026, 10, 25), ""), (date(2026, 10, 31), "witch"), (date(2026, 11, 1), ""), (date(2027, 3, 26), "bunny"), (date(2027, 3, 29), "bunny"), (date(2027, 3, 30), ""), (date(2026, 7, 14), "")])
def test_what_to_wear(day, hat):
    assert hats.hat_for(day) == hat


def test_easter():
    assert [hats.easter(year) for year in (2024, 2025, 2026, 2027, 2038, 2049)] == [date(2024, 3, 31), date(2025, 4, 20), date(2026, 4, 5), date(2027, 3, 28), date(2038, 4, 25), date(2049, 4, 18)]


def test_every_hat_can_be_drawn(qt):
    for hat in ("santa", "party", "witch", "bunny"):
        image = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        hats.draw(p, hat, QPointF(50, 60), 20)
        p.end()
        assert image.pixelColor(50, 60).alpha() == 0 and any(image.pixelColor(x, y).alpha() for y in range(20, 50) for x in (40, 45, 50, 55)), hat


@pytest.mark.parametrize("rest_as", ["cloud", "waves"])
def test_nothing_of_a_hat_or_a_heart_stays_behind(qt, monkeypatch, rest_as):
    import numpy as np
    pill, dice = Pill(), random.Random(3)
    monkeypatch.setattr(pill, "_run", lambda: None)
    pill.wear(rest_as, True, 0, 0, 0)
    pill.wear_hat("santa")
    pill.place(QRect(0, 0, 800, 800), .5)
    pill.show()
    for n in range(24):
        if n % 6 == 0:
            pill.beam()
        pill.show_card(dice.choice([Card(), Card(mood=Mood.DONE, title="Anytime."), Card(mood=Mood.THINKING, title="Thinking")]))
        for _ in range(dice.choice((3, 9, 40))):
            pill.advance(1 / 60)
            qt.processEvents()
        seen = qt.primaryScreen().grabWindow(pill.winId()).toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        whole = QImage(seen.size(), QImage.Format.Format_ARGB32_Premultiplied)
        whole.fill(0)
        pill.render(whole, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        a, b = (np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.width(), 4).astype(int) for im in (seen, whole))
        assert (abs(a - b) > 24).any(2).sum() < 12, n
    pill.close()


def rub(pill, *xs, y=26):
    for x in xs:
        spot = QPointF(pill._anchor + x, y)
        pill.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, spot, spot, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def test_it_likes_to_be_stroked(qt, monkeypatch):
    pill = Pill()
    pill.place(QRect(0, 0, 800, 800), .5)
    rub(pill, -20, -10, 0, 10, 20)
    assert not pill._loved, "somebody only passed by"
    rub(pill, 10, -10, 12, -12, 14, -14)
    assert pill._loved > 2
    for _ in range(90):
        pill.advance(1 / 60)
    assert pill._hearts and pill.look.happy > .9
    for _ in range(300):
        pill.advance(1 / 60)
    assert not pill._hearts and not pill._loved and pill.look.happy < .1
    rub(pill, -300, 300, -300, 300, -300)
    assert not pill._loved, "that is somewhere else"


def test_less_work_on_a_battery_and_no_movement_for_who_does_not_want_any(qt, monkeypatch):
    pill, moved = Pill(), []
    pill.place(QRect(0, 0, 800, 800), .5)
    pill.show()
    monkeypatch.setattr(pill, "_near", lambda: False)
    advance = pill.advance
    monkeypatch.setattr(pill, "advance", lambda dt: moved.append(advance(dt)))
    pill._blink, pill._next_blink = 1.0, 99.0
    pill._restless = -99.0
    pill.easy = True
    for _ in range(12):                 # on a slow machine the eyes need a moment to come to rest
        pill._restless = -99.0
        pill._tick()
    assert pill._timer.interval() == 66
    pill.easy, pill.calm, before = False, True, len(moved)
    pill._restless = -99.0
    pill._tick()
    assert len(moved) == before and pill._timer.interval() == 100
    pill.show_card(Card(mood=Mood.THINKING, title="Thinking"))
    pill._tick()
    assert len(moved) == before + 1 and pill._timer.interval() < 20, "but it still shows that it works"
    pill.close()


@pytest.mark.parametrize("said, what", [
    ("Thanks!", "thanks"), ("thank you so much, Sky", "thanks"), ("okay, thanks", "thanks"), ("Thanks for that.", "thanks"), ("cheers", "thanks"), ("Good job.", "praise"), ("nice one", "praise"), ("you're the best", "praise"),
    ("You are so cute!", "praise"), ("I love you", "praise"), ("wow, well done", "praise"), ("thank Nora for the cake", ""), ("write a thank you note", ""), ("good", ""), ("nice weather today", ""), ("love songs", ""), ("you're wrong", ""), ("", "")])
def test_kind_words(said, what):
    assert address.is_kind(said) == what
