"""Sky without a face: five bars that move like a voice. They say the same as the face, each mood in its own way."""
from __future__ import annotations

import math

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter

from ..contracts import Mood
from .theme import SKINS, color, mix

CREST = (.42, .78, 1.0, .66, .38)       # how tall they are next to each other
CHECK = (1.5, 8.0, 2.5, -3.5, -9.0)     # how far up or down they have to go to look like a check mark
STEP, WIDE, TALL = 7.2, 4.4, 32.0       # from one to the next, how wide one is, and how tall the tallest gets, in a bar 38 high


def heights(mood: Mood, t: float, loud: float = 0.0, progress: float | None = None) -> list[float]:
    """How tall each of them wants to be, 0 to 1. loud is what the microphone hears."""
    full = 1.0 if progress is None else progress
    return [max({
        Mood.LISTENING: tall * (.26 + .74 * loud * (.72 + .28 * math.sin(t * 11 + n * 2))),
        Mood.THINKING: .20 + .58 * math.exp(-(n - 2 - 2.3 * math.sin(t * 2.7)) ** 2 / 1.1),       # it wanders from side to side
        Mood.ACTING: .30 + .46 * abs(math.sin(t * 4.6 + n * .85)),
        Mood.ASKING: tall * (.56 + .16 * math.sin(t * 3)),
        Mood.PAUSED: 0.0, Mood.DONE: 0.0, Mood.ERROR: 0.0,
        Mood.LOADING: .34 + .30 * tall if n < full * 5 else 0.0,
    }.get(mood, tall * (.34 + .10 * math.sin(t * 1.7 + n * 1.25))), .13) for n, tall in enumerate(CREST)]


def draw(p: QPainter, x: float, y: float, k: float, tall: list[float], check: float, top, deep) -> None:
    """Around a point. check goes from 0 to 1 when they turn into a check mark."""
    p.setPen(Qt.PenStyle.NoPen)
    for n, each in enumerate(tall):
        high, wide = max(each * TALL, WIDE) * k, WIDE * k
        p.setBrush(color(mix(mix(deep, top, .62 + .095 * n), (1, 1, 1), .06)))
        p.drawRoundedRect(QRectF(x + (n - 2) * STEP * k - wide / 2, y + check * CHECK[n] * k - high / 2, wide, high), wide / 2, wide / 2)


def picture(mood: Mood, px: int, scale: float) -> QImage:
    """One mood, standing still, in the middle of a square."""
    image = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw(p, px / 2, px / 2, .86 * scale, heights(mood, 2.55, .85), float(mood == Mood.DONE), SKINS[mood].top, SKINS[mood].deep)
    p.end()
    return image


def small(px: int, top, deep, on_white: bool = False) -> QImage:
    """For the icon next to the clock. At 16 dots everything has to sit exactly on them, or it is a blur."""
    image = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    wide = max(round(px * .125), 2)
    gap = max(round((px - 5 * wide) / 5.5), 1)
    left = (px - 5 * wide - 4 * gap) // 2
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    for n, tall in enumerate((.40, .74, 1.0, .62, .36)):
        high = max(round(px * .94 * tall / 2) * 2 - px % 2, wide)
        shade = mix(deep, top, .30 + .06 * n) if on_white else mix(mix(deep, top, .70 + .075 * n), (1, 1, 1), .10)
        p.setBrush(color(shade))
        p.drawRoundedRect(QRectF(left + n * (wide + gap), (px - high) / 2, wide, high), wide / 2, wide / 2)
    p.end()
    return image
