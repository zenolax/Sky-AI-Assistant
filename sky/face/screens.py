"""Logical pixels (Qt) to physical pixels (Windows, contracts.Rect) and back, on any mix of monitors."""
from __future__ import annotations

from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QGuiApplication, QScreen

from ..contracts import Rect


def _native(screen: QScreen) -> Rect:
    g, k = screen.geometry(), screen.devicePixelRatio()     # Qt keeps a monitor's origin in physical pixels
    return Rect(g.x(), g.y(), g.x() + round(g.width() * k), g.y() + round(g.height() * k))


def to_physical(r: QRectF, screen: QScreen) -> Rect:
    n, k = _native(screen), screen.devicePixelRatio()
    x, y = n.left + (r.x() - n.left) * k, n.top + (r.y() - n.top) * k
    return Rect(round(x), round(y), round(x + r.width() * k), round(y + r.height() * k))


def to_logical(r: Rect) -> QRect:
    x, y = r.center
    screens = QGuiApplication.screens()
    screen = next((s for s in screens if _native(s).contains(x, y)), QGuiApplication.primaryScreen())
    n, k = _native(screen), screen.devicePixelRatio()
    return QRect(round(n.left + (r.left - n.left) / k), round(n.top + (r.top - n.top) / k),
                 max(1, round(r.width / k)), max(1, round(r.height / k)))


def home_screen(name: str) -> QScreen:
    """The monitor the ball lives on: the one it was dragged to, or the main one."""
    return next((s for s in QGuiApplication.screens() if s.name() == name), QGuiApplication.primaryScreen())
