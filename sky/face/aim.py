"""Shows where the next click lands: a frame of light closes in on the control, then a ripple."""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QWidget

from .theme import SKINS, color, ease, mix
from ..contracts import Mood

LOCK, LENGTH = .20, .85         # seconds until the frame sits tight, and until everything has faded
MARGIN = 60


def draw(p: QPainter, spot: QRectF, age: float) -> None:
    """Paint the animation at `age` seconds around `spot`."""
    accent = SKINS[Mood.ACTING].top
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(Qt.BrushStyle.NoBrush)
    k = ease(age / LOCK)
    fade = k * (1 - ease((age - .5) / (LENGTH - .5)))
    grow = 4 + 18 * (1 - k)
    frame = spot.adjusted(-grow, -grow, grow, grow)
    radius = min(12.0, frame.height() / 2)
    for width, alpha in ((9, .10), (5, .20), (2, .95)):
        p.setPen(QPen(color(mix(accent, (1, 1, 1), .25), alpha * fade), width))
        p.drawRoundedRect(frame, radius, radius)
    for delay in (0.0, .13):
        r = (age - LOCK - delay) / (LENGTH - LOCK - .13)
        if 0 < r < 1:
            size = 6 + 38 * (1 - (1 - r) ** 2.4)
            p.setPen(QPen(color(mix(accent, (1, 1, 1), .4), .85 * (1 - r) ** 1.5), 3.2 * (1 - r) + .6))
            p.drawEllipse(spot.center(), size, size)


class Aim(QWidget):
    """A see-through window that never catches the mouse."""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._spot = QRectF()
        self._start = 0.0
        self.see = 0.0          # how see-through, 0 to 1
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def at(self, spot: QRect) -> None:
        """Point at a rectangle on the screen (logical pixels)."""
        if spot.width() > 900 or spot.height() > 420:       # a whole page or editor: mark just the middle
            c = spot.center()
            spot = QRect(c.x() - 18, c.y() - 18, 36, 36)
        self.setGeometry(spot.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN))
        self._spot = QRectF(QPointF(MARGIN, MARGIN), spot.size())
        self._start = time.perf_counter()
        self._timer.start(16)
        self.show()

    def _tick(self) -> None:
        if time.perf_counter() - self._start > LENGTH:
            self._timer.stop()
            self.hide()
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setOpacity(1 - .9 * self.see)
        draw(p, self._spot, time.perf_counter() - self._start)
