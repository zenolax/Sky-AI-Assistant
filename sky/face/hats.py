"""What it wears on holidays. Drawn around a ball with its middle at (0, 0) and a radius of 1."""
from __future__ import annotations

import math
from collections.abc import Callable
from datetime import date, timedelta
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

HEADROOM = 7.0              # pixels that the cloud comes down for it


@lru_cache(8)
def easter(year: int) -> date:
    """The way Gauss did it, as set right by others since."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    h = (19 * a + b - d - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    i, k = divmod(c, 4)
    n = (32 + 2 * e + 2 * i - h - k) % 7
    month, day = divmod(h + n - 7 * ((a + 11 * h + 22 * n) // 451) + 114, 31)
    return date(year, month, day + 1)


def hat_for(day: date) -> str:
    """ "santa", "party", "witch", "bunny", or "" on an ordinary day."""
    if day.month == 12 and 10 <= day.day <= 26:
        return "santa"
    if (day.month, day.day) in ((12, 31), (1, 1)):
        return "party"
    if day.month == 10 and day.day >= 26:
        return "witch"
    if timedelta(-2) <= day - easter(day.year) <= timedelta(1):
        return "bunny"
    return ""


def draw(p: QPainter, hat: str, middle: QPointF, r: float, squash: float = 0.0, tilt: float = 0.0) -> None:
    """On a ball of this size. It goes along when the ball is squashed or leans."""
    if hat not in _HATS:
        return
    p.save()
    p.translate(middle)
    p.rotate(math.degrees(tilt))
    p.translate(0, squash * r)
    p.scale(r, r)
    p.setPen(Qt.PenStyle.NoPen)
    _HATS[hat](p)
    p.restore()


def _shape(start: tuple[float, float], *curves: tuple[float, ...]) -> QPainterPath:
    path = QPainterPath(QPointF(*start))
    for curve in curves:
        points = [QPointF(*curve[n:n + 2]) for n in range(0, len(curve), 2)]
        (path.lineTo if len(points) == 1 else path.quadTo if len(points) == 2 else path.cubicTo)(*points)
    path.closeSubpath()
    return path


def _paint(p: QPainter, path: QPainterPath, light: tuple[int, int, int], dark: tuple[int, int, int]) -> None:
    box = path.boundingRect()
    g = QLinearGradient(box.topLeft(), box.bottomRight())
    g.setColorAt(0, QColor(*light))
    g.setColorAt(1, QColor(*dark))
    p.setBrush(g)
    p.drawPath(path)


def _fluff(p: QPainter, x: float, y: float, r: float) -> None:
    g = QRadialGradient(QPointF(x - r * .3, y - r * .4), r * 1.7)
    g.setColorAt(0, QColor(255, 255, 255))
    g.setColorAt(.6, QColor(238, 243, 252))
    g.setColorAt(1, QColor(176, 190, 216))
    p.setBrush(g)
    p.drawEllipse(QPointF(x, y), r, r)


def _santa(p: QPainter) -> None:
    _paint(p, _shape((-.80, -.60), (-.72, -1.20, -.20, -1.48, .28, -1.36), (.78, -1.24, 1.10, -.98, 1.16, -.62), (1.02, -.70, .92, -.80, .72, -.82), (.80, -.60)), (244, 62, 66), (158, 14, 34))
    fold = QPainterPath(QPointF(.30, -1.16))
    fold.quadTo(QPointF(.62, -1.02), QPointF(.74, -.80))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(120, 8, 26, 130), .05, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(fold)
    brim = QPainterPath(QPointF(-.80, -.58))
    brim.quadTo(QPointF(0, -.98), QPointF(.80, -.58))
    g = QLinearGradient(0, -.95, 0, -.45)
    g.setColorAt(0, QColor(255, 255, 255))
    g.setColorAt(1, QColor(196, 208, 230))
    p.setPen(QPen(g, .27, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(brim)
    p.setPen(Qt.PenStyle.NoPen)
    _fluff(p, 1.15, -.56, .19)


def _party(p: QPainter) -> None:
    p.save()
    p.translate(.12, -.76)
    p.rotate(11)
    p.scale(.88, .88)
    cone = _shape((-.46, .06), (-.02, -.76), (.46, .06), (0, .24, -.46, .06))
    _paint(p, cone, (120, 226, 255), (96, 66, 236))
    p.setClipPath(cone)
    p.setPen(QPen(QColor(255, 214, 92), .11))
    for y in (-.46, -.18, .10):
        p.drawLine(QPointF(-.6, y + .10), QPointF(.6, y - .10))
    p.setClipping(False)
    p.setPen(QPen(QColor(255, 120, 190), .075, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for angle in range(-70, 71, 35):
        a = math.radians(angle)
        p.drawLine(QPointF(-.02, -.76), QPointF(-.02 + .19 * math.sin(a), -.76 - .19 * math.cos(a)))
    p.restore()


def _witch(p: QPainter) -> None:
    _paint(p, _shape((-.52, -.70), (-.34, -1.10, -.16, -1.36, .24, -1.52), (.40, -1.56, .60, -1.46, .70, -1.34), (.44, -1.36, .38, -1.20, .52, -.70), (0, -.56, -.52, -.70)), (104, 74, 158), (34, 20, 62))
    band = QPainterPath(QPointF(-.47, -.83))
    band.quadTo(QPointF(0, -.70), QPointF(.47, -.83))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 146, 38), .13))
    p.drawPath(band)
    p.setPen(Qt.PenStyle.NoPen)
    _paint(p, _shape((-1.02, -.60), (-.56, -.78, -.40, -.72, 0, -.66), (.40, -.72, .56, -.78, 1.02, -.60), (.60, -.40, -.60, -.40, -1.02, -.60)), (92, 64, 142), (30, 18, 56))


def _bunny(p: QPainter) -> None:
    for side in (-1, 1):
        p.save()
        p.translate(side * .34, -.74)
        p.rotate(side * 14)
        _paint(p, _shape((-.17, .10), (-.30, -.40, -.18, -.84, 0, -.84), (.18, -.84, .30, -.40, .17, .10), (0, .16, -.17, .10)), (255, 255, 255), (198, 208, 230))
        p.setBrush(QColor(255, 158, 186))
        p.drawEllipse(QRectF(-.09, -.68, .18, .60))
        p.restore()


_HATS: dict[str, Callable[[QPainter], None]] = {"santa": _santa, "party": _party, "witch": _witch, "bunny": _bunny}
