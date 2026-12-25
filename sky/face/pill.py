"""Sky at the top of the screen: a little ball that hides behind a cloud, and the bar that comes out of the edge when it's needed.

One see-through window draws everything. What it says is described by a Card; how it gets there is up
to springs. It knows nothing about the agent: app.py shows cards and listens to signals.
"""
from __future__ import annotations

import math
import random
import re
import time
from collections import deque
from dataclasses import dataclass, field, replace
from functools import lru_cache

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QCursor, QFontMetricsF, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPen, QRadialGradient, QTextLayout, QTextOption)
from PySide6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QWidget

from ..contracts import Mood
from . import hats, wave, winlook
from .ball import MARGIN, Ball, Look
from .dance import FLOOR, Dancer
from .theme import FOAM, INK, PLAIN, SKINS, Spring, accent, color, css, ease, font, mix

CANVAS_W, CANVAS_H = 700, 480
BALL, SMALL = 38, 28        # diameter in the bar, and behind the cloud
ROW, CORNER, SHOULDER = 54, 22, 13      # height of a bar with one line, its round corners, and how it flows into the edge
FLOAT = 10                  # distance to the edge for those who'd rather have it float
TEXT_X = 12 + BALL + 13
WIDE, NARROW = 560, 490
TITLE, NOTE, BODY = 15, 12.5, 13.5
TITLE_LINE, NOTE_LINE, BODY_LINE = 21, 17, 19
BODY_LINES = 11             # more than that goes on another page, see pages()
BUTTON, ICON = 32, 28       # height of a button, and size of one that is only a picture
REST = 25.0                 # where the middle of the cloud is, from the edge
CLOUD = 54.0
KEY, CANCEL = 27, "Cancel"  # width of the Esc key on a card, and what stands next to it
VOICE = 13                  # bars that show a voice


@dataclass(frozen=True)
class Button:
    id: str
    label: str
    main: bool = False
    icon: str = ""          # "copy", "check", "close" or "stay" instead of the label
    on: bool = False        # an icon that is switched on


@dataclass(frozen=True)
class Card:
    """What the bar says right now."""
    mood: Mood = Mood.IDLE
    title: str = ""
    note: str = ""                      # small line below
    body: str = ""                      # boxed: exactly what is about to be sent, typed, opened
    buttons: tuple[Button, ...] = ()
    field: str | None = None            # placeholder of the text field; None = no field
    mic: bool = False                   # show the microphone button
    progress: float | None = None       # the ball fills up
    hint: str = ""                      # small, beside the buttons: how to say it
    close: bool = False                 # has an x to put it away
    esc: bool = False                   # in the small line stands the key that cancels it all


CLOSE = Button("close", "Close", icon="close")


class PillButton(QAbstractButton):
    def __init__(self, parent: "Pill", spec: Button) -> None:
        super().__init__(parent)
        self.spec, self._pill = spec, parent
        self.setText(spec.label)
        self.setAccessibleName(spec.label)
        self.setToolTip(spec.label if spec.icon else "")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.clicked.connect(lambda: parent.pressed.emit(spec.id))
        self._hover = Spring(0, 24, 0)

    @staticmethod
    def width_of(label: str) -> float:
        return QFontMetricsF(font(13, True)).horizontalAdvance(label) + 28

    def step(self, dt: float) -> None:
        self._hover.target = 1.0 if self.underMouse() or self.hasFocus() else 0.0
        self._hover.step(dt)

    @property
    def still(self) -> bool:
        return self._hover.still

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self._pill.text_alpha)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        h, down = self._hover.value, self.isDown()
        if down:
            r.adjust(1, 1, -1, -1)
        round_ = r.height() / 2
        if self.spec.icon and self.spec.on:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color(SKINS[Mood.LISTENING].top, .22 + .12 * h))
            p.drawEllipse(r)
            draw_icon(p, self.spec.icon, r.center(), color(mix(SKINS[Mood.LISTENING].top, (1, 1, 1), .25)))
        elif self.spec.icon:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(30 * h)))
            p.drawEllipse(r)
            draw_icon(p, self.spec.icon, r.center(), QColor(240, 247, 255, int(max(150, 150 + 60 * self._pill.see_bar) * (1 - h) + 255 * h)))
        elif self.spec.main:
            top = self._pill.look.top
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color(mix(top, (1, 1, 1), .12 + .22 * h)))
            p.drawRoundedRect(r, round_, round_)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(24 + 22 * h)))
            p.drawRoundedRect(r, round_, round_)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), round_, round_)
        if not self.spec.icon:
            p.setPen(INK if self.spec.main else FOAM)
            p.setFont(font(13, True))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())


def draw_icon(p: QPainter, name: str, c: QPointF, ink: QColor) -> None:
    """Thin lines, all of the same weight."""
    p.save()
    p.translate(c)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(ink, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if name == "close":
        p.drawLine(QPointF(-4, -4), QPointF(4, 4))
        p.drawLine(QPointF(4, -4), QPointF(-4, 4))
    elif name == "check":
        p.drawPolyline([QPointF(-5, .5), QPointF(-1.5, 4), QPointF(5, -4)])
    elif name == "copy":
        p.drawRoundedRect(QRectF(-2.5, -2.5, 8.5, 8.5), 2.2, 2.2)
        path = QPainterPath(QPointF(-3.6, 2.2))
        path.cubicTo(-5.6, 2.2, -6, 1.6, -6, .2)
        path.lineTo(-6, -3.8)
        path.cubicTo(-6, -5.4, -5.4, -6, -3.8, -6)
        path.lineTo(.2, -6)
        path.cubicTo(1.6, -6, 2.2, -5.6, 2.2, -3.6)
        p.drawPath(path)
    elif name == "stay":                    # an ear that stays open: a voice that comes in, again and again
        p.drawArc(QRectF(-6.8, -6.8, 13.6, 13.6), 52 * 16, 296 * 16)
        p.drawPolyline([QPointF(3.9, -8.3), QPointF(4.9, -5.0), QPointF(1.6, -4.5)])
        for x, high in ((-2.7, 1.1), (0, 2.5), (2.7, 1.1)):
            p.drawLine(QPointF(x, -high), QPointF(x, high))
    elif name == "speak":
        path = QPainterPath(QPointF(-6.4, -2.2))
        for x, y in ((-3.9, -2.2), (-.6, -5.2), (-.6, 5.2), (-3.9, 2.2), (-6.4, 2.2)):
            path.lineTo(x, y)
        path.closeSubpath()
        p.drawPath(path)
        p.drawArc(QRectF(-1.4, -3, 6, 6), -52 * 16, 104 * 16)
        p.drawArc(QRectF(-3.4, -5.8, 11.6, 11.6), -50 * 16, 100 * 16)
    elif name == "search":
        p.drawEllipse(QPointF(-1.2, -1.2), 4.4, 4.4)
        p.drawLine(QPointF(2.1, 2.1), QPointF(5.4, 5.4))
    elif name == "try":                     # an arrow into the bar at the top of the screen
        p.drawLine(QPointF(0, 5), QPointF(0, -4.4))
        p.drawPolyline([QPointF(-3.8, -.8), QPointF(0, -4.6), QPointF(3.8, -.8)])
    elif name == "mic":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(-2.8, -8, 5.6, 10), 2.8, 2.8)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(ink, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(-5.6, -6, 11.2, 11), 180 * 16, 180 * 16)
        p.drawLine(QPointF(0, 5), QPointF(0, 7.6))
    p.restore()


def key_width() -> float:
    return KEY + 6 + QFontMetricsF(font(NOTE)).horizontalAdvance(CANCEL)


def draw_key(p: QPainter, x: float, y: float, ink: QColor) -> None:
    """A key as it is on the keyboard, and what pressing it does."""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(ink.red(), ink.green(), ink.blue(), 62))              # its side
    p.drawRoundedRect(QRectF(x, y - 6.2, KEY, 14), 4, 4)
    p.setBrush(QColor(38, 43, 58))                                          # its top
    p.drawRoundedRect(QRectF(x + .8, y - 5.6, KEY - 1.6, 11.6), 3.2, 3.2)
    p.setPen(QPen(ink, 1))
    p.setFont(font(9.5, True))
    p.drawText(QRectF(x, y - 6.2, KEY, 12.4), Qt.AlignmentFlag.AlignCenter, "Esc")
    p.restore()
    _draw_lines(p, CANCEL, font(NOTE), QRectF(x + KEY + 6, y - NOTE_LINE / 2, 80, NOTE_LINE), NOTE_LINE, False, ink)


class Pill(QWidget):
    submitted = Signal(str)     # the text field, on Enter
    typed = Signal()            # the user started typing
    pressed = Signal(str)       # a button's id, "mic" or "close"
    opened = Signal()           # the little one was clicked
    dismissed = Signal()        # Esc in the field, or a click on a card without buttons
    away = Signal()             # a click somewhere else
    menu = Signal(QPoint, bool) # a right click: where on the screen, and whether it was on the text field
    moved = Signal(str, float)  # dragged along the top edge: monitor name, position 0 to 1
    poked = Signal()            # somebody clicked on the dancer
    offered = Signal(bool)      # somebody holds a file over us, or doesn't any more
    dropped = Signal(list, str) # and lets go: the paths, or else the text
    recalled = Signal(int)      # the arrow keys in the text field: 1 for the wish before, -1 for the one after

    def __init__(self, backdrop=None) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Sky")
        self.setFixedSize(CANVAS_W, CANVAS_H)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.backdrop = backdrop            # glass.Backdrop, or None for plain dark glass
        self.seen = True                    # whether pictures of the screen show us
        self._monitor = QRect(0, 0, CANVAS_W, CANVAS_H)
        self.rest_as, self.attached = "cloud", True             # what it is when nobody needs it, and whether the bar is part of the edge
        self.bar_as = "ball"                                    # and what moves in the bar: a face, or a wave
        self.see_bar = self.see_rest = self.see_ball = 0.0      # how see-through they are, 0 to 1

        self.card = Card()
        self._shown = Card()                # the text on screen; lags behind while it fades
        self.look = Look()
        self.text_alpha = 0.0
        self._clock = random.uniform(0, 50)
        self._level = 0.0
        self._talk = Spring(0, 30, 0)       # how loud it is talking right now
        self._loud = Spring(0, 26, 0)
        self._voice: deque[float] = deque([0.0] * VOICE, VOICE)     # how loud it was lately, for the bars
        self._voice_age = 0.0
        self._hearing = Spring(0, 14, 0)    # the bars take the place of the microphone
        self._attentive = Spring(0, 12, 0)  # it listens, although nobody has said its name
        self._murmur = Spring(0, 24, 0)     # and how loud it is then
        self._wave = [.1] * 5               # how tall each part of the wave in the bar is, and how much of a check mark it is
        self._check = 0.0
        self._target: tuple[float, float] | None = None
        self._blink, self._next_blink = 9.0, 2.5
        self._open = Spring(0, 15, .22)     # 0 behind the cloud, 1 in the bar
        self._glass = Spring(0, 23, 0)      # how visible the bar is
        self._w, self._h = Spring(CLOUD, 19, .12), Spring(ROW, 18, .10)
        self._peek = Spring(0, 13, .25)     # the little one looks over the cloud when the mouse comes near
        self._there = Spring(1, 12, .1)     # 0 when there is nothing to see at rest
        self._dancer = Dancer()
        self._music, self._first = None, ""     # what it dances to whenever there is nothing else to do, and what it begins with
        self._home = Spring(1, 14, 0)       # 0 while it is out dancing
        self._left, self._chip = "", Spring(0, 14, 0)           # what a timer has left, and how visible that is
        self._mark = Spring(0, 14, .3)
        self.hat = ""                       # what it wears today, see hats.py
        self.easy = self.calm = False       # on a battery, and for somebody who doesn't like things that move
        self._hearts: list[list[float]] = []
        self._loved, self._beat = 0.0, 0.0  # how long it goes on beaming, and until the next heart
        self._stroke = [0.0, 0.0, 0.0, -9.0]        # where the mouse last turned around, which way it goes, how often it did, and when
        self._jolt = Spring(0, 24, .72)     # squash and stretch
        self._shake = 0.0
        self._drops: list[list[float]] = []
        self._was_inked = QRect(0, 0, CANVAS_W, CANVAS_H)
        self._anchor = CANVAS_W / 2
        self._balls: dict[int, Ball] = {}
        self._shadow: QImage | None = None
        self._cloud: tuple[object, QImage] | None = None
        self._least = self._least_now = PLAIN       # how dark clear glass has to be for the words on it
        self._buttons: list[PillButton] = []
        self._drag: tuple[float, bool] | None = None
        self._was_down = False              # a mouse button, anywhere
        self._hands_off, self._through = False, None    # clicks go through all of it, or through where the mouse is right now
        self._layouts: dict[Card, Pill._Layout] = {}
        self._gaze = (0.0, 0.0)
        self._restless = 0.0                # when something last moved that the eye follows

        self.field = QLineEdit(self)
        self.field.setFrame(False)
        self.field.setFont(font(15.5))
        self.field.setMaxLength(2000)
        self.field.setAcceptDrops(False)    # or a file would become an address in it
        self.field.returnPressed.connect(self._submit)
        self.field.textEdited.connect(lambda _t: self.typed.emit())
        self.field.installEventFilter(self)
        self.field.hide()
        self.dress()

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._last = None

    # --- what app.py calls ---

    def dress(self) -> None:
        """The colours have changed."""
        self.field.setStyleSheet(f"QLineEdit{{background:transparent;color:rgb(240,247,255);selection-background-color:{css(accent().top, .43)}}}")
        pal = self.field.palette()
        pal.setColor(pal.ColorRole.PlaceholderText, QColor(240, 247, 255, int(115 + 85 * self.see_bar)))
        self.field.setPalette(pal)
        self._cloud = None

    def wear(self, rest_as: str, attached: bool, see_bar: float, see_rest: float, see_ball: float, bar_as: str = "ball") -> None:
        """How it should look: see the fields of the same names."""
        self.rest_as, self.attached, self.see_bar, self.see_rest, self.see_ball = rest_as, attached, see_bar, see_rest, see_ball
        self.bar_as = bar_as
        self._shadow = None
        self.dress()
        self.update()
        self._run()

    @property
    def is_open(self) -> bool:
        return self._open.target == 1

    def show_card(self, card: Card) -> None:
        if self._shown == self.card != card and replace(card, hint="") == replace(self.card, hint=""):
            self.card = self._shown = card      # no reason to blink, with somebody's mouse on the way to a button
            return self._run()
        before, self.card = self.card, card
        was_open = self.is_open
        opening = card.mood != Mood.IDLE or card.title != "" or card.field is not None
        self._open.target = self._glass.target = 1.0 if opening else 0.0
        if opening:
            self._dancer.finish(bow=False)
            if not was_open:                    # it grows out of where the cloud was
                self._was_down = True
                if self._glass.value < .05:
                    self._w.set(CLOUD)
                    self._h.set(ROW)
            layout = self._layout(card)
            self._w.target, self._h.target = layout.w, layout.h
        else:
            self._w.target, self._h.target = CLOUD, ROW
        if card.mood != before.mood:
            if card.mood == Mood.DONE:
                self._jolt.velocity += 4.5
                if self.bar_as == "ball":
                    self.splash(14)
            elif card.mood == Mood.ERROR:
                self._shake = 1.0
            elif card.mood in (Mood.ASKING, Mood.LISTENING):
                self._jolt.velocity -= 2.6
        if card.field is None or not opening:
            self.field.hide()
        self._run()

    def prick_up(self) -> None:
        """The little one looks up: was that my name?"""
        if self.isVisible() and self.card == Card():
            self._jolt.velocity -= 4.0
            self._peek.velocity += 7.0
            self._run()

    def nudge(self) -> None:
        """I heard you, but that isn't enough."""
        self._jolt.velocity -= 3.5
        self._run()

    def set_level(self, loudness: float) -> None:
        """Microphone loudness, 0 to 1."""
        self._level = min(max(loudness, 0.0), 1.0)

    def talk(self, loudness: float) -> None:
        """How loud its own voice is right now, 0 to 1. The liquid moves along."""
        self._talk.target = min(max(loudness, 0.0), 1.0)
        if loudness > .05:
            self._run()

    def mark(self, on: bool) -> None:
        """A dot on the cloud: there is something nobody has seen yet."""
        if on != bool(self._mark.target):
            self._mark.target = float(on)
            self._run()

    def count_down(self, left: str) -> None:
        """How much time is left on a timer, for beside the cloud."""
        if left != self._left:
            self._left = left
            self._run() if bool(left) != bool(self._chip.target) else self.update(self._inked())
            self._chip.target = float(bool(left))

    def dance(self, music, first: str = "") -> None:
        """From now on, dance whenever there is nothing else to be seen here. Without music: take a bow, that's it."""
        self._music, self._first = music, first
        if music is None:
            self._dancer.finish()
        elif self._dancer.out:
            self._dancer.begin(music, first)
        self._run()

    def _stage(self) -> QPointF:
        """The middle of the floor it dances on."""
        room = self._dancer.reach().right() + 4
        return QPointF(min(max(self._anchor, room), CANVAS_W - room), FLOOR)

    def attend(self, on: bool) -> None:
        """From now on it listens without being called, or not any more. That has to be seen."""
        self._attentive.target = 1.0 if on else 0.0
        if not on:
            self._murmur.target = 0.0
        self._run()

    def murmur(self, loudness: float) -> None:
        """How loud it is while it listens like that, 0 to 1."""
        self._murmur.target = min(max(loudness, 0.0), 1.0) if self._attentive.target else 0.0
        if loudness > .1:
            self._run()

    def glass_changed(self) -> None:
        """Something moved behind the glass. If we move as well, we are being painted anyway."""
        if self._glass.value > .02 and self._timer.interval() > 16:
            self.update(self._was_inked)

    def let_through(self, on: bool) -> None:
        """Clicks fall through to whatever is below, because the agent works the mouse."""
        self._hands_off = on
        self._feel()

    def _feel(self) -> None:
        """What can be seen catches the mouse, the shadow around it doesn't."""
        p = QPointF(self.mapFromGlobal(QCursor.pos()))
        spot = self.capsule() if self.is_open else self._dancer.body().translated(self._stage()) if self._dancer.out else self.tray()
        on_us = spot.adjusted(-3, -3, 3, 3).contains(p)
        through = self._hands_off or not (on_us or self._drag)
        if through != self._through:
            self._through = through
            winlook.click_through(self, through)

    def look_at(self, x: float | None, y: float | None = None) -> None:
        """Point the eyes at a spot on the screen (logical pixels). None: back to following the mouse."""
        self._target = None if x is None else (x, y)
        self._run()

    def place(self, monitor: QRect, where: float) -> None:
        """Sit at the top edge of a monitor (logical pixels), `where` from 0 (left) to 1 (right)."""
        x = monitor.left() + 34 + (monitor.width() - 68) * where
        left = min(max(x - CANVAS_W / 2, monitor.left()), monitor.right() + 1 - CANVAS_W) if monitor.width() > CANVAS_W else monitor.left()
        self._anchor = x - round(left)
        self._monitor = monitor
        self.move(round(left), monitor.top())

    def wear_hat(self, hat: str) -> None:
        self.hat = self._dancer.hat = hat
        self.update()
        self._run()

    def beam(self, seconds: float = 2.4) -> None:
        """It likes that."""
        if self._loved < .1:
            self._jolt.velocity -= 3.0
            self._beat = 0.0
        self._loved = seconds
        self._run()

    def _rub(self, p: QPointF) -> None:
        """Somebody strokes it: the mouse goes back and forth over it, a few times in a row."""
        x, y, d = self._ball_spot()
        on_it = math.hypot(p.x() - x, p.y() - y) < d * .8 if self.is_open else self.tray().contains(p)
        now, (turned, way, times, last) = time.monotonic(), self._stroke
        if not on_it or self._dancer.out or now - last > .7:
            self._stroke = [p.x(), 0.0, 0.0, now if on_it else -9.0]
        elif abs(p.x() - turned) > 5:
            going = math.copysign(1.0, p.x() - turned)
            times += going == -way
            self._stroke = [p.x(), going, times, now]
            if times >= 3:
                self.beam()

    def splash(self, count: int) -> None:
        cx, cy, d = self._ball_spot()
        for _ in range(count):
            a = random.uniform(-math.pi * .95, -math.pi * .05)
            v = random.uniform(80, 220)
            self._drops.append([cx + math.cos(a) * d * .42, cy + math.sin(a) * d * .30, math.cos(a) * v, math.sin(a) * v,
                                random.uniform(1.1, 2.8), 0.0, random.uniform(.40, .75)])

    def capsule(self, settled: bool = False) -> QRectF:
        """The bar in window coordinates. Settled: as big as it gets on the way to where it's going."""
        w, h = max(self._w.value, CLOUD), max(self._h.value, ROW * .6)
        if settled:
            w, h = max(w, self._w.target), max(h, self._h.target)
        side = (SHOULDER if self.attached else 0) + 14
        cx = min(max(self._anchor, w / 2 + side), CANVAS_W - w / 2 - side)
        return QRectF(cx - w / 2, 0 if self.attached else FLOAT, w, h)

    def tray(self) -> QRectF:
        """Where the little one hides, in window coordinates."""
        return QRectF(self._anchor - CLOUD / 2 - 2, 2, CLOUD + 4, REST + 12 + self._low)

    # --- layout ---

    @dataclass
    class _Layout:
        w: float
        h: float
        title: QRectF
        note: QRectF
        body: QRectF
        field: QRectF
        mic: QRectF
        buttons: list[QRectF]               # of the card, in its order, and the x last if there is one
        wrap: bool
        hint: QRectF = field(default_factory=QRectF)

    def _layout(self, c: Card) -> "_Layout":
        """Where everything goes, relative to the bar's top left corner."""
        if c not in self._layouts:
            if len(self._layouts) > 20:
                self._layouts.clear()
            self._layouts[c] = self._lay_out(c)
        return self._layouts[c]

    def _lay_out(self, c: Card) -> "_Layout":
        none = QRectF()
        tw = QFontMetricsF(font(TITLE, True)).horizontalAdvance(c.title)
        nw = QFontMetricsF(font(NOTE)).horizontalAdvance(c.note) + (key_width() + 10 * bool(c.note) if c.esc else 0)
        noted = bool(c.note or c.esc)
        labels = [b for b in c.buttons if not b.icon]
        icons = [b for b in c.buttons if b.icon] + ([CLOSE] if c.close else [])
        widths = [PillButton.width_of(b.label) for b in labels]
        row_w = sum(widths) + 7 * max(0, len(widths) - 1)
        icon_w = len(icons) * (ICON + 2)
        mic_w = 36 if c.mic else 0

        def in_order(words: list[QRectF], pictures: list[QRectF]) -> list[QRectF]:
            words, pictures = list(words), list(pictures)
            return [(pictures if b.icon else words).pop(0) for b in c.buttons] + pictures

        def corner(w: float, y: float) -> list[QRectF]:
            return [QRectF(w - 12 - icon_w + n * (ICON + 2), y, ICON, ICON) for n in range(len(icons))]

        if c.field is not None and not c.title:
            w = WIDE
            right = w - 12 - icon_w
            return self._Layout(w, ROW, none, none, none, QRectF(TEXT_X, 9, right - mic_w - TEXT_X - 8, 36), QRectF(right - 32, (ROW - 32) / 2, 32, 32) if c.mic else none,
                                in_order([], corner(w, (ROW - ICON) / 2)), False)

        one_line = TEXT_X + max(tw, nw) + 22 + (row_w + 14 if widths else 0) + (icon_w - 4 if icons else 0)
        if not c.body and c.field is None and one_line <= WIDE + 40 and "\n" not in c.title:
            w = max(one_line, 172)
            top = (ROW - TITLE_LINE - (NOTE_LINE if noted else 0)) / 2
            right = w - 12 - icon_w
            room = right - TEXT_X - (row_w + 14 if widths else 0)
            title = QRectF(TEXT_X, top, room, TITLE_LINE)
            note = QRectF(TEXT_X, top + TITLE_LINE - 1, room, NOTE_LINE) if noted else none
            x, spots = right - row_w - (4 if icons else 0), []
            for bw in widths:
                spots.append(QRectF(x, (ROW - BUTTON) / 2, bw, BUTTON))
                x += bw + 7
            return self._Layout(w, ROW, title, note, none, none, none, in_order(spots, corner(w, (ROW - ICON) / 2)), False)

        w = NARROW if not c.field else WIDE
        inner = w - TEXT_X - 24
        beside = inner - max(icon_w - 12, 0)        # what stands next to the x is shorter
        lines = min(len(_wrap(c.title, font(TITLE, True), beside)), 9)
        top = max((ROW - lines * TITLE_LINE) / 2, 16)
        title = QRectF(TEXT_X, top, beside, lines * TITLE_LINE)
        y = title.bottom()
        note = none
        if noted:
            note = QRectF(TEXT_X, y + 1, beside, NOTE_LINE)
            y = note.bottom()
        body = none
        if c.body:
            n = min(len(_wrap(c.body, font(BODY), inner - 28)), BODY_LINES)
            body = QRectF(TEXT_X, max(y + 10, 16 + ICON if icons else 0), inner, n * BODY_LINE + 20)
            y = body.bottom()
        field = mic = none
        if c.field is not None:
            y = max(y, 12 + ICON - 6 if icons else 0)
            field = QRectF(TEXT_X + 14, y + 10, inner - mic_w - 24, 36)
            if c.mic:
                mic = QRectF(TEXT_X + inner - 36, y + 12, 32, 32)
            y = field.bottom()
        spots, hint = [], none
        if widths:
            x = TEXT_X
            for bw in widths:
                spots.append(QRectF(x, y + 13, bw, BUTTON))
                x += bw + 7
            if c.hint and x + 6 + QFontMetricsF(font(NOTE)).horizontalAdvance(c.hint) <= w - 22:
                hint = QRectF(x + 6, y + 13 + (BUTTON - NOTE_LINE) / 2, w - 22 - x - 6, NOTE_LINE)
            y += 13 + BUTTON
        return self._Layout(w, max(ROW, y + 16), title, note, body, field, mic, in_order(spots, corner(w, 13)), True, hint)

    @property
    def _low(self) -> float:
        """It comes down a little when it wears a hat, or that would be cut off."""
        return hats.HEADROOM if self.hat else 0.0

    def _ball_spot(self) -> tuple[float, float, float]:
        """Centre and diameter of the ball in window coordinates."""
        k, cap = self._open.value, self.capsule()
        g = min(max(self._glass.value, 0), 1)
        x = self._anchor + (cap.left() + 12 + BALL / 2 - self._anchor) * g
        up = self._peek.value
        low = self._low
        idle_y = REST + low - 5.5 - 3.5 * up + .5 * math.sin(self._clock * 1.1) + 34 * (self._there.value - 1)
        y = idle_y + (cap.top() + ROW / 2 + low * .45 - idle_y) * k
        d = SMALL + 1.5 * up + (BALL - SMALL) * min(max(k, 0), 1.08)
        return x + math.sin(self._shake * 40) * 4 * self._shake, y, d

    # --- movement ---

    def _pace(self) -> int:
        """Milliseconds between two pictures. A fast monitor gets twice as many."""
        screen = self.screen()
        return 8 if screen and screen.refreshRate() > 100 and not self.easy else 16

    def _run(self) -> None:
        self._restless = time.perf_counter()
        if self.isVisible() and (not self._timer.isActive() or self._timer.interval() != self._pace()):
            self._timer.start(self._pace())

    def _tick(self) -> None:
        now = time.perf_counter()
        if self.calm and now - self._restless > .5 and self.card.mood == Mood.IDLE and not self._dancer.out and self._near() == bool(self._peek.target):
            self._last = None               # nothing goes on, and nobody wants to see liquid move
            self._feel()
            self._watch_clicks()
            return self._timer.start(100) if self._timer.interval() != 100 else None
        dt = .016 if self._last is None else min(now - self._last, .05)
        self._last = now
        self._feel()
        self._watch_clicks()
        self.advance(dt)
        gaze = self.look.look_x, self.look.look_y
        if math.dist(gaze, self._gaze) > .004 or self._blink < .2 or self._drops or self._shown != self.card or self.card.mood != Mood.IDLE or not all(
                s.still for s in (self._open, self._glass, self._peek, self._there, self._w, self._h, self._murmur, self._home, self._chip, self._mark)) or not all(
                b.still for b in self._buttons):
            self._restless = now
        self._gaze = gaze
        if self._dancer.out or self._hearts or self._loved:
            self._restless = now
        wanted = self._pace() if now - self._restless < .35 else 66 if self.easy else 33        # only the liquid moves a little: less work
        wanted = max(wanted, 12) if self._dancer.out else wanted        # a dancer is a lot to paint
        if self._timer.interval() != wanted:
            self._timer.start(wanted)

    def _watch_clicks(self) -> None:
        """Somebody clicked, and not on us: they have moved on."""
        down, before = winlook.mouse_down(), self._was_down
        self._was_down = down
        if down and not before and self.is_open:
            spot, menu = QCursor.pos(), QApplication.activePopupWidget()
            if not self.capsule().adjusted(-4, -4, 4, 4).contains(QPointF(self.mapFromGlobal(spot))) and not (menu and menu.geometry().contains(spot)):
                self.away.emit()

    def advance(self, dt: float) -> None:
        """Move everything forward by dt seconds and repaint."""
        self._clock += dt
        if self._music and not self._dancer.out and not self.is_open and self._glass.value < .3:
            self._dancer.begin(self._music, self._first)
            self._first = ""
        self._dancer.step(dt, time.perf_counter())
        self._home.target = 0.0 if self._dancer.out else 1.0
        near = not self.is_open and not self._dancer.out and self._near()
        self._peek.target = 1.0 if near else 0.0
        self._there.target = 1.0 if near or self.is_open or self.rest_as != "nothing" or self._attentive.target or self._mark.target else 0.0
        for s in (self._open, self._glass, self._w, self._h, self._peek, self._there, self._jolt, self._loud, self._hearing, self._talk,
                  self._attentive, self._murmur, self._home, self._chip, self._mark):
            s.step(dt)
        listening = self.card.mood == Mood.LISTENING
        self._loud.target = self._level if listening else 0.0
        self._hearing.target = 1.0 if listening else 0.0
        self._voice_age += dt
        if self._voice_age > .045:
            self._voice_age = 0.0
            self._voice.append(self._loud.value)
        self._shake = max(0.0, self._shake - dt * 2.2)
        for d in self._drops:
            d[0] += d[2] * dt
            d[1] += d[3] * dt
            d[3] += 620 * dt
            d[5] += dt
        self._drops = [d for d in self._drops if d[5] < d[6]]
        self._love(dt)
        self._swap_text(dt)
        self._pose(dt)
        self._ripple(dt)
        self._place_widgets(dt)
        self._least += (self._least_now - self._least) * (1 - math.exp(-dt * 7))         # gently, when the window behind it changes
        if self.backdrop and self._glass.value < .02:
            self.backdrop.watch(self)
        now = self._inked()
        self.update(now | self._was_inked)      # only the part that changed: at rest it costs next to nothing
        self._was_inked = now

    def _love(self, dt: float) -> None:
        """While it beams, small hearts rise from it."""
        self._loved, self._beat = max(self._loved - dt, 0.0), self._beat - dt
        if self._loved > .6 and self._beat <= 0:
            x, y, d = self._ball_spot()
            if not self.is_open and self.rest_as == "waves":
                y = 18 + self._low
            side = random.choice((-1, 1))
            self._hearts.append([x + side * random.uniform(.1, .7) * d, y + d * .3, side * random.uniform(4, 16), random.uniform(26, 44), random.uniform(3.4, 5.4), 0.0, random.uniform(.9, 1.3)])
            self._beat = random.uniform(.16, .30)
        for h in self._hearts:                  # downwards, because above it the screen ends
            h[0] += (h[2] + 9 * math.sin(h[5] * 7 + h[4] * 9)) * dt
            h[1] += h[3] * dt
            h[5] += dt
        self._hearts = [h for h in self._hearts if h[5] < h[6]]

    def _inked(self) -> QRect:
        """Everything that isn't empty right now."""
        x, y, d = self._ball_spot()
        half = d * MARGIN / 2 + 2
        r = QRectF(x - half, y - half, half * 2, half * 2)
        if self._glass.value < .99:
            r |= self.tray().adjusted(-14, -8, 14, 16)
            if self._chip.value > .01:
                r |= self._chip_spot().adjusted(-3, -3, 3, 3)
        if self._glass.value > .01:
            r |= self.capsule().adjusted(-36, -28, 36, 44)
        for drop in self._drops:
            r |= QRectF(drop[0] - 8, drop[1] - 8, 16, 16)
        for heart in self._hearts:
            r |= QRectF(heart[0] - 9, heart[1] - 9, 18, 18)
        if self._dancer.out:
            r |= self._dancer.reach().translated(self._stage())
        return r.toAlignedRect()

    def _near(self) -> bool:
        p = QPointF(self.mapFromGlobal(QCursor.pos()))
        if self.rest_as == "nothing" and self._there.target == 0:
            return abs(p.x() - self._anchor) < 70 and -2 <= p.y() < 3       # only at the very edge, or it would jump at everybody
        return abs(p.x() - self._anchor) < 52 and -2 <= p.y() < 50

    def _swap_text(self, dt: float) -> None:
        """Old words fade out, the bar changes shape, new words fade in."""
        if self._shown != self.card:
            self.text_alpha -= dt / .08
            if self.text_alpha <= 0:
                self.text_alpha = 0.0
                self._shown = self.card
                self._make_buttons()
        elif abs(self._w.value - self._w.target) < 24 and abs(self._h.value - self._h.target) < 18 and self._glass.value > .93 * self._glass.target:
            self.text_alpha = min(1.0, self.text_alpha + dt / .16)

    def _pose(self, dt: float) -> None:
        """Ease the ball's look towards what its mood asks for."""
        c, t, k = self.card, self._clock, self.look
        skin = SKINS[c.mood]
        want = Look(top=skin.top, deep=skin.deep)
        if self._target:
            gx, gy = self._target
        else:
            cur = QCursor.pos()
            gx, gy = cur.x(), cur.y()
        bx, by, _ = self._ball_spot()
        here = self.mapToGlobal(QPointF(bx, by))
        dx, dy = gx - here.x(), gy - here.y()
        far = math.hypot(dx, dy) or 1.0
        pull = far / (far + 130)            # softly, so the eyes never stop dead or jump when the mouse passes by
        want.look_x, want.look_y = dx / far * pull * .9, dy / far * pull * .9
        loud = self._loud.value
        if c.mood == Mood.LISTENING:
            want.level, want.wave, want.glow = .47 + .12 * loud, .16 + 1.0 * loud, .75 + .8 * loud
            want.left = want.right = 1.12 + .12 * loud
            want.look_x *= .5
            want.look_y = want.look_y * .5 - .1
        elif c.mood == Mood.THINKING:
            want.level, want.wave, want.swirl, want.glow = .60, .30, 1.0, .9
            want.look_x, want.look_y = .42 * math.sin(t * 1.15), -.52 + .10 * math.sin(t * 2.1)
            want.left = want.right = .82
        elif c.mood == Mood.ACTING:
            want.level, want.wave, want.glow = .70, .42, 1.0
            want.left = want.right = .82
        elif c.mood == Mood.ASKING:
            want.level, want.wave, want.glow = .48, .22, .85 + .15 * math.sin(t * 3)
            want.left, want.right, want.tilt = 1.2, .84, .15 + .04 * math.sin(t * 2)
        elif c.mood == Mood.PAUSED:
            want.level, want.wave, want.glow = .32 + .02 * math.sin(t * 1.4), .03, .3
            want.left = want.right = 0.0
            want.look_x, want.look_y = 0.0, .12
        elif c.mood == Mood.DONE:
            want.level, want.wave, want.happy, want.glow = .78, .32, 1.0, 1.0
            want.look_x, want.look_y = 0.0, 0.0
        elif c.mood == Mood.ERROR:
            want.level, want.wave, want.dizzy, want.glow = .22, .12, 1.0, .7
            want.look_x, want.look_y = 0.0, 0.0
        elif c.mood == Mood.LOADING:
            want.level = .12 + .82 * (c.progress if c.progress is not None else .4 + .1 * math.sin(t * 2))
            want.look_x, want.look_y = .1 * math.sin(t), .5 - want.level
        else:
            want.glow, want.wave = .40 + .25 * self._peek.value, .16 + .15 * self._peek.value
            if not self.is_open:                # most of it is behind the cloud, so the liquid stands high enough to be seen
                want.level = .60
                want.look_y = min(want.look_y, .35) - .10
                if self._attentive.target:      # all ears
                    want.top, want.deep, want.glow = SKINS[Mood.LISTENING].top, SKINS[Mood.LISTENING].deep, .85
                    want.wave, want.left, want.right = want.wave + .8 * self._murmur.value, 1.12, 1.12

        if self._loved and c.mood in (Mood.IDLE, Mood.DONE):
            want.happy, want.glow, want.wave, want.look_x, want.look_y = 1.0, 1.0, .5, 0.0, 0.0
        talk = self._talk.value
        want.wave, want.glow, want.level = want.wave + .95 * talk, want.glow + .5 * talk, want.level + .05 * talk

        soft, quick = 1 - math.exp(-dt * 7), 1 - math.exp(-dt * 13)
        k.top, k.deep = mix(k.top, want.top, soft), mix(k.deep, want.deep, soft)
        for name in ("level", "glow", "swirl", "tilt"):
            setattr(k, name, getattr(k, name) + (getattr(want, name) - getattr(k, name)) * soft)
        for name in ("wave", "look_x", "look_y", "happy", "dizzy"):
            setattr(k, name, getattr(k, name) + (getattr(want, name) - getattr(k, name)) * quick)
        k.squash = min(max(self._jolt.value * .9 + min(max(-self._open.velocity * .010, -.14), .14), -.24), .24)

        self._blink += dt
        if self._blink > self._next_blink:
            self._blink, self._next_blink = 0.0, random.choice((.32, 2.4, 3.6, 5.2))
        lid = 1.0
        if self._blink < .17 and want.left > .1:
            lid = abs(self._blink / .17 * 2 - 1) ** 1.5
        k.left += (want.left * lid - k.left) * (1 if lid < 1 else quick)
        k.right += (want.right * lid - k.right) * (1 if lid < 1 else quick)

    # --- text field and buttons ---

    def _make_buttons(self) -> None:
        for b in self._buttons:
            b.hide()
            b.deleteLater()
        self._buttons = [PillButton(self, spec) for spec in (*self._shown.buttons, *([CLOSE] if self._shown.close else []))]

    def _place_widgets(self, dt: float) -> None:
        settled = self._shown == self.card and self.text_alpha > 0
        if not settled:
            room = self.capsule().toAlignedRect()
            for b in self._buttons:
                b.setVisible(b.isVisible() and room.contains(b.geometry()))
                b.update()
            return
        cap, layout = self.capsule(), self._layout(self._shown)
        for b, spot in zip(self._buttons, layout.buttons):
            b.setGeometry(spot.translated(cap.topLeft()).toAlignedRect())
            b.step(dt)
            b.setVisible(True)
            b.update()
        if self.card.field is not None:
            spot = layout.field.adjusted(0, 0, -(VOICE * 5 - 26) * self._hearing.value, 0) if self.card.mic else layout.field
            self.field.setGeometry(spot.translated(cap.topLeft()).toAlignedRect())
            self.field.setPlaceholderText(self.card.field)
            if not self.field.isVisible():
                self.field.show()
                self.field.setFocus()

    def _submit(self) -> None:
        text = self.field.text().strip()
        if text:
            self.submitted.emit(text)

    def showEvent(self, e) -> None:
        self._through = None                # a new window starts without
        self._run()
        super().showEvent(e)

    def hideEvent(self, e) -> None:
        self._timer.stop()
        self._dancer = Dancer()             # it comes in anew when we do
        self._dancer.hat = self.hat
        if self.backdrop:
            self.backdrop.watch(self)
        super().hideEvent(e)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.field and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.dismissed.emit()
            return True
        if obj is self.field and event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.recalled.emit(1 if event.key() == Qt.Key.Key_Up else -1)
            return True
        if obj is self.field and event.type() == QEvent.Type.ContextMenu:
            self.menu.emit(event.globalPos(), True)
            return True
        return super().eventFilter(obj, event)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            self.dragMoveEvent(e)
            self.offered.emit(True)

    def dragMoveEvent(self, e) -> None:
        e.setDropAction(Qt.DropAction.CopyAction)       # or Explorer believes that we took it
        e.accept()

    def dragLeaveEvent(self, _e) -> None:
        self.offered.emit(False)

    def dropEvent(self, e) -> None:
        self.dragMoveEvent(e)
        urls = e.mimeData().urls()
        paths = [url.toLocalFile() for url in urls if url.isLocalFile()]
        self.dropped.emit(paths, "" if paths else "\n".join(url.toString() for url in urls) or e.mimeData().text())

    def changeEvent(self, e) -> None:
        if e.type() == QEvent.Type.ActivationChange and not self.isActiveWindow() and self.field.isVisible():
            QTimer.singleShot(200, self._still_away)
        super().changeEvent(e)

    def _still_away(self) -> None:
        """Alt+Tab is moving on, too. Unless it was only a window that pushed itself to the front for a moment."""
        if self.field.isVisible() and not self.isActiveWindow() and QApplication.activePopupWidget() is None:
            self.away.emit()

    def _mic_rect(self) -> QRectF:
        if self._shown != self.card or not self.card.mic:
            return QRectF()
        r = self._layout(self.card).mic.translated(self.capsule().topLeft())
        return r.adjusted(-(VOICE * 5 - 26) * self._hearing.value, 0, 0, 0)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = (e.position().x() - self._anchor, False)

    def mouseMoveEvent(self, e) -> None:
        p = e.position()
        self._rub(p)
        on_mic = self._mic_rect().contains(p)
        self.setCursor(Qt.CursorShape.PointingHandCursor if on_mic or not self.is_open else Qt.CursorShape.ArrowCursor)
        if self._drag and e.buttons() & Qt.MouseButton.LeftButton and not self.is_open:
            start, moving = self._drag
            if moving or abs(p.x() - self._anchor - start) > 6:
                self._drag = (start, True)
                here = self.mapToGlobal(p)
                screen = QGuiApplication.screenAt(here.toPoint())
                m = screen.geometry() if screen else self._monitor
                self.place(m, min(max((here.x() - start - m.left() - 34) / max(m.width() - 68, 1), 0), 1))
                self._run()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.RightButton:
            return self.menu.emit(e.globalPosition().toPoint(), False)
        drag, self._drag = self._drag, None
        if e.button() != Qt.MouseButton.LeftButton or drag is None:
            return
        if drag[1]:
            m = self._monitor
            screen = QGuiApplication.screenAt(m.center())
            self.moved.emit(screen.name() if screen else "", (self.x() + self._anchor - m.left() - 34) / max(m.width() - 68, 1))
        elif not self.is_open:
            (self.poked if self._dancer.out else self.opened).emit()
        elif self._mic_rect().contains(e.position()):
            self.pressed.emit("mic")
        elif not [b for b in self.card.buttons if not b.icon] and self.card.field is None and self.capsule().contains(e.position()):
            self.dismissed.emit()

    # --- drawing ---

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        glass, solid = min(max(self._glass.value, 0), 1), 1 - .9 * self.see_ball
        if self._dancer.out:
            p.save()
            p.translate(self._stage())
            self._dancer.paint(p, self.devicePixelRatioF(), solid)
            p.restore()
        if glass > .01:
            cap = self.capsule()
            p.setOpacity(glass)
            self._draw_glass(p, cap)
            p.setOpacity(1)
            self._draw_words(p, cap)
        ears = min(max(self._attentive.value, 0), 1)
        here = 1 - self.see_rest * (1 - max(min(max(self._peek.value, 0), 1), .9 * ears))       # up close, and while it listens, it can always be seen
        here *= max(min(max(self._home.value, 0), 1), ears if self.rest_as == "waves" else 0)       # there is only one of it
        gone, shy = min(max(1 - self._there.value, 0), 1), max(1 - glass * 2, 0) * here
        face = (glass if self.bar_as == "ball" else 0) + ((1 - glass) * here if self.rest_as != "waves" else 0)
        if face > .01:
            p.setOpacity(solid * face)
            self._draw_ball(p)
        if self.bar_as == "waves" and glass > .01:
            x, y, d = self._ball_spot()
            p.setOpacity(solid * glass)
            wave.draw(p, x, y, d / BALL * (1 + .5 * self.look.squash), self._wave, self._check, self.look.top, self.look.deep)
        if self.rest_as == "waves":
            self._draw_waves(p, shy * (1 - gone))
        else:
            self._draw_cloud(p, shy)
        if ears * glass > .01:
            self._draw_ears(p, ears * glass)
        if self._mark.value > .01 and glass < .5:
            self._draw_mark(p, 1 - glass * 2)
        if self._chip.value > .01 and glass < .5:
            self._draw_chip(p, min(self._chip.value, 1) * (1 - glass * 2))
        p.setOpacity(1)
        self._draw_drops(p)
        self._draw_hearts(p)

    def _shape(self, r: QRectF, by: float = 0.0, whole: bool = True) -> QPainterPath:
        """The outline of the bar, a little further in by `by` pixels. Not whole: without the line along the edge of the screen."""
        path, c = QPainterPath(), CORNER - by
        if not self.attached:
            path.addRoundedRect(r.adjusted(by, by, -by, -by), c, c)
            return path
        left, right, top, bottom, s, k = r.left() + by, r.right() - by, r.top(), r.bottom() - by, SHOULDER + by, .38
        path.moveTo(left - s, top - 3 if whole else top)
        path.lineTo(left - s, top)
        path.cubicTo(left - s * k, top, left, top + s * k, left, top + s)
        path.lineTo(left, bottom - c)
        path.cubicTo(left, bottom - c * k, left + c * k, bottom, left + c, bottom)
        path.lineTo(right - c, bottom)
        path.cubicTo(right - c * k, bottom, right, bottom - c * k, right, bottom - c)
        path.lineTo(right, top + s)
        path.cubicTo(right, top + s * k, right + s * k, top, right + s, top)
        if whole:
            path.lineTo(right + s, top - 3)
            path.closeSubpath()
        return path

    def _draw_glass(self, p: QPainter, cap: QRectF) -> None:
        clear = self.see_bar
        self._draw_shadow(p, cap, 1 - .75 * clear)
        shape, wide = self._shape(cap), cap.adjusted(-SHOULDER, -4, SHOULDER, 0)
        p.save()
        p.setClipPath(shape)
        frost = self.backdrop.paint(p, self, wide.adjusted(-4, 0, 4, 8), self.seen) if self.backdrop else None
        self._least_now = PLAIN if frost is None else frost
        a = 248 if frost is None else 214
        a += (255 * self._least - a) * clear        # as clear as words can stand
        g = QLinearGradient(cap.topLeft(), cap.bottomLeft())
        g.setColorAt(0, QColor(11, 13, 20, int(a)))
        g.setColorAt(1, QColor(18, 21, 31, int(a)))
        p.fillRect(wide, g)
        bx, by, _ = self._ball_spot()
        spill = QRadialGradient(QPointF(bx, by), 150)       # the ball lights up the glass around it, just a little
        spill.setColorAt(0, color(self.look.top, .15 * self.look.glow * (1 - .5 * clear)))
        spill.setColorAt(1, color(self.look.deep, 0))
        p.fillRect(wide, spill)
        p.restore()

        g = QLinearGradient(cap.topLeft(), cap.bottomLeft())
        g.setColorAt(0, QColor(255, 255, 255, 0 if self.attached else 34))
        g.setColorAt(1, QColor(255, 255, 255, 30))
        edge = self._shape(cap, .5, whole=False)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(g), 1))
        p.drawPath(edge)
        if self.card.mood in (Mood.THINKING, Mood.ACTING, Mood.LOADING):      # a light glides along the rim
            at = .5 - .5 * math.cos(self._clock * 1.9)
            run = QRadialGradient(QPointF(cap.left() + 14 + (cap.width() - 28) * at, cap.bottom()), 78)
            run.setColorAt(0, color(mix(self.look.top, (1, 1, 1), .35), .95))
            run.setColorAt(.5, color(self.look.top, .35))
            run.setColorAt(1, color(self.look.top, 0))
            p.setPen(QPen(QBrush(run), 1.6))
            p.drawPath(edge)

    def _draw_words(self, p: QPainter, cap: QRectF) -> None:
        if self.text_alpha <= 0:
            return
        c, lay = self._shown, self._layout(self._shown)
        p.save()
        p.setClipPath(self._shape(cap))         # it may be shrinking, and what is drawn outside never gets wiped off
        p.setOpacity(self.text_alpha)
        p.translate(cap.left(), cap.top() + (1 - ease(self.text_alpha)) * 4)
        quiet = QColor(240, 247, 255, int(150 + 65 * self.see_bar))        # on clear glass small words need more to stand out
        if c.title:
            _draw_lines(p, c.title, font(TITLE, True), lay.title, TITLE_LINE, lay.wrap, FOAM)
        if c.note:
            _draw_lines(p, c.note, font(NOTE), lay.note, NOTE_LINE, False, quiet)
        if c.esc:
            draw_key(p, lay.note.left() + (QFontMetricsF(font(NOTE)).horizontalAdvance(c.note) + 10 if c.note else 0), lay.note.center().y(), quiet)
        if c.hint and not lay.hint.isEmpty():
            _draw_lines(p, c.hint, font(NOTE), lay.hint, NOTE_LINE, False, quiet)
        if c.body:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 14) if self.see_bar < .3 else QColor(0, 0, 0, 60))
            p.drawRoundedRect(lay.body, 12, 12)
            _draw_lines(p, c.body, font(BODY), lay.body.adjusted(14, 10, -14, -10), BODY_LINE, True, QColor(240, 247, 255, 228))
        if c.field is not None and c.title:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 16))
            p.drawRoundedRect(QRectF(lay.field.left() - 14, lay.field.top(), (lay.mic.right() + 4 if c.mic else lay.field.right() + 14) - lay.field.left() + 14,
                                     lay.field.height()), 12, 12)
        if c.mic:
            self._draw_mic(p, lay.mic)
        p.restore()

    def _draw_mic(self, p: QPainter, r: QRectF) -> None:
        """A microphone, or the voice it hears."""
        k = min(max(self._hearing.value, 0), 1)
        if k < 1:
            draw_icon(p, "mic", r.center(), QColor(240, 247, 255, int(170 * (1 - k))))
        if k > 0:
            p.setPen(Qt.PenStyle.NoPen)
            top = self.look.top
            for n, loud in enumerate(self._voice):
                x = r.right() - 3 - (VOICE - n) * 5 * k
                high = (3 + 21 * loud ** .8 * (.72 + .28 * math.sin(n * 1.9 + self._clock * 7))) * k
                p.setBrush(color(mix(top, (1, 1, 1), .10), (.35 + .65 * n / VOICE) * k))
                p.drawRoundedRect(QRectF(x, r.center().y() - high / 2, 2.6, high), 1.3, 1.3)

    def _draw_ball(self, p: QPainter) -> None:
        x, y, d = self._ball_spot()
        if y + d < 0:
            return
        scale = self.devicePixelRatioF()
        px = max(16, round(d * MARGIN * scale / 2) * 2)
        ball = self._balls.get(px)
        if ball is None:
            if len(self._balls) > 24:
                self._balls.clear()
            ball = self._balls[px] = Ball(px)
        data = ball.draw(self.look, self._clock)
        image = QImage(data.data, px, px, px * 4, QImage.Format.Format_RGBA8888_Premultiplied)
        side = px / scale
        p.drawImage(QRectF(x - side / 2, y - side / 2, side, side), image)
        hats.draw(p, self.hat, QPointF(x, y), d / 2, self.look.squash, self.look.tilt)

    def _draw_cloud(self, p: QPainter, seen: float) -> None:
        """It hides behind this. When it comes out, the cloud thins and lets go."""
        if seen <= .01:
            return
        k = self.devicePixelRatioF()
        key = (k, accent())
        if self._cloud is None or self._cloud[0] != key:
            self._cloud = key, cloud(k, accent().top)
        image, grow = self._cloud[1], 1 + .35 * min(max(self._glass.value, 0), 1) + .03 * self._peek.value
        w, h = image.width() / k * grow, image.height() / k * grow
        y = REST + self._low + 5.5 + .8 * math.sin(self._clock * .8) + 34 * (self._there.value - 1)
        p.setOpacity(seen)
        p.drawImage(QRectF(self._anchor - w / 2 + 1.2 * math.sin(self._clock * .5), y - h / 2, w, h), image)

    def _draw_mark(self, p: QPainter, seen: float) -> None:
        big, skin = max(self._mark.value, 0) * (1 + .06 * math.sin(self._clock * 2.4)), SKINS[Mood.ASKING]
        spot = QPointF(self._anchor + 20, 9 + self._low + 34 * (self._there.value - 1))
        p.setOpacity(seen)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(12, 15, 23, 235))
        p.drawEllipse(spot, 6.4 * big, 6.4 * big)
        p.setBrush(color(mix(skin.top, (1, 1, 1), .12)))
        p.drawEllipse(spot, 4.3 * big, 4.3 * big)

    def _chip_spot(self) -> QRectF:
        """Beside the cloud, on the side where there is room."""
        w = QFontMetricsF(font(12, True)).horizontalAdvance(re.sub(r"\d", "0", self._left or "0:00")) + 18
        x = self._anchor + 34
        return QRectF(x if x + w < CANVAS_W - 4 else self._anchor - 34 - w, 8.5 + self._low, w, 19)

    def _draw_chip(self, p: QPainter, seen: float) -> None:
        r = self._chip_spot()
        p.setOpacity(seen)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.setBrush(QColor(14, 17, 26, 235))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(FOAM)
        p.setFont(font(12, True))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self._left)

    def _draw_waves(self, p: QPainter, seen: float) -> None:
        """The other way to wait: a small capsule with a wave in it."""
        if seen <= .01:
            return
        grow = 1 + .10 * self._peek.value
        w, h = 46 * grow, 24 * grow
        r = QRectF(self._anchor - w / 2, 18 + self._low - h / 2 + 34 * (self._there.value - 1), w, h)
        p.setOpacity(seen)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.setBrush(QColor(14, 17, 26, 235))
        p.drawRoundedRect(r, h / 2, h / 2)
        p.setPen(Qt.PenStyle.NoPen)
        for n, tall in enumerate(wave.CREST):
            high = (4 + 9.5 * tall * (.72 + .28 * math.sin(self._clock * (1.6 + 2.2 * self._peek.value) + n * 1.25))) * grow
            loud = min(max(self._talk.value, self._murmur.value, 0), 1)
            high += loud * (h * .8 - high) * (.55 + .45 * math.sin(self._clock * 13 + n * 2.1))
            p.setBrush(color(mix(self.look.deep, self.look.top, .55 + .11 * n)))
            p.drawRoundedRect(QRectF(r.center().x() - 11.2 * grow + n * 5 * grow, r.center().y() - high / 2, 2.6 * grow, high), 1.3 * grow, 1.3 * grow)
        hats.draw(p, self.hat, QPointF(r.left() + 10 * grow, r.top() + 10.5 * grow), 10 * grow, tilt=-.42)

    def _ripple(self, dt: float) -> None:
        """Ease the wave in the bar towards what its mood asks for. The face has its own way of saying the same, see _pose()."""
        mood, loud, talk = self.card.mood, min(max(self._loud.value, 0), 1), min(max(self._talk.value, 0), 1)
        for n, want in enumerate(wave.heights(mood, self._clock, loud, self.card.progress)):
            want += talk * max(wave.CREST[n] * .95 - want, 0) * (.55 + .45 * math.sin(self._clock * 13 + n * 2.1))
            self._wave[n] += (want - self._wave[n]) * (1 - math.exp(-dt * (26 if talk > .05 or mood == Mood.LISTENING else 11)))
        self._check += ((mood == Mood.DONE) * (1 - talk) - self._check) * (1 - math.exp(-dt * 10))

    def _draw_ears(self, p: QPainter, seen: float) -> None:
        """A little sign that somebody can just go on talking."""
        x, y, d = self._ball_spot()
        c, skin = QPointF(x + d * .37, y + d * .36), SKINS[Mood.LISTENING]
        p.setOpacity(seen)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(12, 15, 23, 240))
        p.drawRoundedRect(QRectF(c.x() - 9, c.y() - 6.5, 18, 13), 6.5, 6.5)
        p.setBrush(color(mix(skin.top, (1, 1, 1), .10)))
        loud = min(max(self._murmur.value, self._loud.value, 0), 1)
        for n, tall in enumerate((.7, 1.0, .7)):
            high = 2.6 + (1.6 + 5.0 * loud) * tall * (.70 + .30 * math.sin(self._clock * (2.2 + 9 * loud) + n * 1.7))
            p.drawRoundedRect(QRectF(c.x() - 5.2 + n * 4 , c.y() - high / 2, 2.4, high), 1.2, 1.2)

    def _draw_drops(self, p: QPainter) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        for x, y, vx, vy, r, age, life in self._drops:
            fade = 1 - age / life
            p.setBrush(color(mix(self.look.top, (1, 1, 1), .35), min(1, fade * 1.6)))
            stretch = min(math.hypot(vx, vy) / 700, .5)
            p.save()
            p.translate(x, y)
            p.rotate(math.degrees(math.atan2(vy, vx)))
            p.drawEllipse(QPointF(0, 0), r * (1 + stretch) * (.5 + .5 * fade), r * (1 - stretch * .5) * (.5 + .5 * fade))
            p.restore()

    def _draw_hearts(self, p: QPainter) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        for x, y, _vx, _vy, size, age, life in self._hearts:
            k = min(age / .18, 1) * min((life - age) / .35, 1)
            p.save()
            p.translate(x, y)
            p.scale(size * (.5 + .5 * k), size * (.5 + .5 * k))
            p.setOpacity(k)
            p.setBrush(QColor(255, 92, 138))
            p.drawPath(HEART)
            p.restore()

    def _draw_shadow(self, p: QPainter, cap: QRectF, strong: float) -> None:
        """A soft shadow, stretched like a border image so any size costs the same."""
        blur, drop = 30, 7
        corner = CORNER + blur
        if self._shadow is None:
            n = corner * 2 + 2
            axis = np.abs(np.arange(n) + .5 - n / 2) - (n / 2 - blur - CORNER)
            x, y = np.meshgrid(axis, axis)
            dist = np.sqrt(np.maximum(x, 0) ** 2 + np.maximum(y, 0) ** 2) + np.minimum(np.maximum(x, y), 0) - CORNER
            a = np.clip(1 - (dist + 6) / (blur + 6), 0, 1) ** 2.4 * .46
            rgba = np.zeros((n, n, 4), np.uint8)
            rgba[..., 3] = (a * 255).astype(np.uint8)
            self._shadow = QImage(rgba.tobytes(), n, n, n * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
        s, n = self._shadow, self._shadow.width()
        r = cap.translated(0, drop).adjusted(-blur, -blur - (60 if self.attached else 0), blur, blur)       # above the edge nobody sees it
        k = self.devicePixelRatioF()
        snap = lambda *values: [round(v * k) / k for v in values]      # whole pixels, or the seams show
        xs = snap(r.left(), r.left() + corner, r.right() - corner, r.right())
        ys = snap(r.top(), r.top() + corner, r.bottom() - corner, r.bottom())
        us = (0, corner, n - corner, n)
        p.save()
        p.setOpacity(p.opacity() * strong)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for i in range(3):
            for j in range(3):
                if xs[i + 1] - xs[i] < .01 or ys[j + 1] - ys[j] < .01:
                    continue            # Qt draws an empty target at full size
                p.drawImage(QRectF(QPointF(xs[i], ys[j]), QPointF(xs[i + 1], ys[j + 1])), s,
                            QRectF(QPointF(us[i], us[j]), QPointF(us[i + 1], us[j + 1])))
        p.restore()


def _heart() -> QPainterPath:
    path = QPainterPath(QPointF(0, .95))
    path.cubicTo(-1.5, -.1, -1.05, -1.15, -.42, -1.0)
    path.cubicTo(-.18, -.95, -.05, -.75, 0, -.55)
    path.cubicTo(.05, -.75, .18, -.95, .42, -1.0)
    path.cubicTo(1.05, -1.15, 1.5, -.1, 0, .95)
    return path


HEART = _heart()


def cloud_shape() -> QPainterPath:
    """A small cloud around (0, 0), about 54 by 20."""
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    path.addRoundedRect(QRectF(-27, -2, 54, 11.5), 5.75, 5.75)
    for x, y, r in ((-14.5, -1.0, 7.6), (-1.0, -2.6, 8.8), (12.5, -1.2, 7.8), (-21, 2.6, 5.6), (20.5, 2.4, 5.8)):
        path.addEllipse(QPointF(x, y), r, r)
    return path.simplified()


def cloud(scale: float, tint) -> QImage:
    """The cloud as a picture, with a soft shadow so that it also shows on white."""
    over, w, h = 3, 74, 40
    k = scale * over
    big = QImage(round(w * k), round(h * k), QImage.Format.Format_ARGB32_Premultiplied)
    big.fill(0)
    p = QPainter(big)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(k, k)
    p.translate(w / 2, h / 2)
    shape = cloud_shape()
    for n in range(9, 0, -1):               # a blur, the cheap way: this is only done once
        p.setPen(QPen(QColor(12, 20, 40, 7), n * 1.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(QColor(12, 20, 40, 7))
        p.drawPath(shape.translated(0, 1.6))
    p.setPen(Qt.PenStyle.NoPen)
    g = QLinearGradient(0, -11, 0, 10)
    g.setColorAt(0, QColor(255, 255, 255))
    g.setColorAt(.55, color(mix((.97, .985, 1), tint, .06)))
    g.setColorAt(1, color(mix((.80, .87, .96), tint, .16)))
    p.setBrush(g)
    p.drawPath(shape)
    p.setClipPath(shape)
    for x, y, r in ((-15.5, -2.2, 6.8), (-2.2, -4.0, 8.0), (11.5, -2.6, 7.0)):         # each puff catches the light from above
        puff = QRadialGradient(QPointF(x - 1, y - 2), r * 1.15)
        puff.setColorAt(0, QColor(255, 255, 255, 235))
        puff.setColorAt(.7, QColor(255, 255, 255, 90))
        puff.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(puff)
        p.drawEllipse(QPointF(x, y), r * 1.15, r * 1.15)
    p.end()
    return big.scaled(round(w * scale), round(h * scale), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def pages(body: str) -> list[str]:
    """A long body cut into pieces that fit the card, so nobody says yes to words they couldn't see."""
    lines = [line.rstrip("\n") for line in _wrap(body, font(BODY), NARROW - TEXT_X - 24 - 28)]
    return ["\n".join(lines[i:i + BODY_LINES]) for i in range(0, len(lines), BODY_LINES)] or [""]


def _wrap(text: str, f, width: float) -> list[str]:
    return _wrapped(text, f.pixelSize(), f.weight() > 550, width)


@lru_cache(64)
def _wrapped(text: str, px: int, bold: bool, width: float) -> list[str]:
    lines, f = [], font(px, bold)
    for part in text.split("\n"):
        layout = QTextLayout(part, f)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        while (line := layout.createLine()).isValid():      # one for an empty text, too
            line.setLineWidth(width)
            lines.append(part[line.textStart():line.textStart() + line.textLength()])
        layout.endLayout()
    return lines


def _draw_lines(p: QPainter, text: str, f, box: QRectF, step: float, wrap: bool, ink: QColor) -> None:
    p.setFont(f)
    p.setPen(ink)
    fm = QFontMetricsF(f)
    room = max(1, round(box.height() / step))
    lines = _wrap(text, f, box.width()) if wrap else [text]
    if len(lines) > room:
        lines = lines[:room]
        lines[-1] = fm.elidedText(lines[-1].rstrip() + "…", Qt.TextElideMode.ElideRight, box.width()) if not lines[-1].endswith("…") else lines[-1]
    for i, line in enumerate(lines):
        line = fm.elidedText(line.rstrip(), Qt.TextElideMode.ElideRight, box.width() + 2)
        p.drawText(QPointF(box.left(), box.top() + i * step + (step + fm.ascent() - fm.descent()) / 2), line)
