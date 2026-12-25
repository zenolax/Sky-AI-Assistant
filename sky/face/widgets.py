"""What the settings are made of: switches, choices, sliders, lists, and the words between them."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QGuiApplication, QHelpEvent, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QListView, QSizePolicy, QToolTip,
                               QVBoxLayout, QWidget)

from . import wave
from .ball import MARGIN, Ball, Look
from .pill import draw_icon
from .theme import FOAM, INK, PRESETS, SKINS, Spring, accent, color, css, font, mix, moods
from ..clock import time_of
from ..contracts import Mood


def sheet() -> str:
    top = accent().top
    return f"""
QLabel{{color:rgb(240,247,255);background:transparent}}
QLabel{{selection-background-color:{css(top, .43)};selection-color:white}}
QLabel[dim="true"]{{color:rgba(240,247,255,150)}}
QFrame#thing{{background:rgba(255,255,255,11);border-radius:12px}}
QLineEdit,QComboBox{{color:rgb(240,247,255);background:rgba(255,255,255,14);border:1px solid rgba(255,255,255,26);border-radius:10px;
  padding:7px 12px;selection-background-color:{css(top, .43)}}}
QLineEdit:focus,QComboBox:focus,QPlainTextEdit:focus{{border:1px solid {css(top, .75)}}}
QPlainTextEdit{{color:rgb(240,247,255);background:rgba(255,255,255,14);border:1px solid rgba(255,255,255,26);border-radius:12px;
  padding:8px 10px;selection-background-color:{css(top, .43)}}}
QScrollBar:vertical{{background:transparent;width:10px;margin:4px 2px}}
QScrollBar::handle:vertical{{background:rgba(255,255,255,60);border-radius:3px;min-height:30px}}
QScrollBar::add-line,QScrollBar::sub-line,QScrollBar::add-page,QScrollBar::sub-page{{background:none;height:0}}
QComboBox::drop-down{{border:none;width:26px}}
QComboBox::down-arrow{{image:none}}
QComboBox QAbstractItemView{{color:rgb(240,247,255);background:rgb(18,21,31);border:1px solid rgba(255,255,255,34);border-radius:10px;padding:5px;outline:none}}
QComboBox QAbstractItemView::item{{min-height:30px;padding:0 9px;border-radius:7px}}
QComboBox QAbstractItemView::item:selected{{background:{css(top, .18)};color:rgb(240,247,255)}}
"""


def lit(more: float = 0.0) -> QColor:
    """What is switched on, or the button to press."""
    return color(mix(accent().top, (1, 1, 1), .12 + more))


class Drawn(QAbstractButton):
    """A button that eases its hover instead of blinking."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hover = Spring(0, 24, 0)
        self._by_key = False
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._step)

    def focusInEvent(self, e) -> None:
        self._by_key = e.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(e)

    def enterEvent(self, _e) -> None:
        self.hover.target = 1.0
        self._clock.start(16)

    def leaveEvent(self, _e) -> None:
        self.hover.target = 0.0
        self._clock.start(16)

    def _step(self) -> None:
        self.hover.step(.016)
        if self.hover.still:
            self._clock.stop()
        self.update()

    def ring(self, p: QPainter, r: QRectF, radius: float) -> None:
        if self.hasFocus() and self._by_key:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(color(accent().top, .9), 1.5))
            p.drawRoundedRect(r, radius, radius)


class Action(Drawn):
    def __init__(self, text: str, main: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.main = main
        self.setFixedHeight(36)
        self.set_text(text)

    def set_text(self, text: str) -> None:
        self.setText(text)
        self.setFixedWidth(round(QFontMetricsF(font(13.5, True)).horizontalAdvance(text)) + 34)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1 if self.isEnabled() else .4)
        r, h = QRectF(self.rect()).adjusted(1, 1, -1, -1), self.hover.value
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(lit(.22 * h) if self.main else QColor(255, 255, 255, int(24 + 22 * h)))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(INK if self.main else FOAM)
        p.setFont(font(13.5, True))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())
        self.ring(p, r.adjusted(2, 2, -2, -2), r.height() / 2)


class Switch(Drawn):
    changed = Signal(bool)

    def __init__(self, on: bool, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setCheckable(True)
        self.setChecked(on)
        self.setFixedSize(48, 28)
        self._knob = Spring(float(on), 22, .2)
        self.toggled.connect(self._flip)
        self.clicked.connect(lambda: self.changed.emit(self.isChecked()))

    def _flip(self, on: bool) -> None:
        self._knob.target = float(on)
        self._clock.start(16)

    def _step(self) -> None:
        self.hover.step(.016)
        self._knob.step(.016)
        if self.hover.still and self._knob.still:
            self._clock.stop()
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        k = min(max(self._knob.value, 0), 1)
        r = QRectF(1.5, 1.5, 45, 25)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 32))
        p.drawRoundedRect(r, 12.5, 12.5)
        p.setBrush(color(mix(accent().deep, accent().top, .80), k))
        p.drawRoundedRect(r, 12.5, 12.5)
        p.setBrush(QColor(255, 255, 255))
        x = 14 + 20 * self._knob.value
        p.drawEllipse(QPointF(x, 14), 9 + self.hover.value * .6, 9 + self.hover.value * .6)
        self.ring(p, QRectF(.8, .8, 46.4, 26.4), 13)


class Choice(QWidget):
    """A few options side by side, one of them lit."""
    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], value: str, name: str) -> None:
        super().__init__()
        self.options, self.value = options, value
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        fm = QFontMetricsF(font(13.5, True))
        self._widths = [fm.horizontalAdvance(label) + 30 for _v, label in options]
        self.setFixedSize(round(sum(self._widths)) + 8, 38)
        i = self._index()
        self._x, self._w = Spring(sum(self._widths[:i]), 20, .14), Spring(self._widths[i], 20, 0)
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._step)

    def _index(self) -> int:
        return next((i for i, (v, _l) in enumerate(self.options) if v == self.value), 0)

    def _step(self) -> None:
        self._x.step(.016)
        self._w.step(.016)
        if self._x.still and self._w.still:
            self._clock.stop()
        self.update()

    def put(self, value: str) -> None:
        """It was changed somewhere else."""
        self.value, i = value, 0
        i = self._index()
        self._x.set(sum(self._widths[:i]))
        self._w.set(self._widths[i])
        self.update()

    def pick(self, i: int) -> None:
        i = min(max(i, 0), len(self.options) - 1)
        if self.options[i][0] != self.value:
            self.value = self.options[i][0]
            self._x.target, self._w.target = sum(self._widths[:i]), self._widths[i]
            self._clock.start(16)
            self.changed.emit(self.value)

    def mousePressEvent(self, e) -> None:
        x = e.position().x() - 4
        for i, w in enumerate(self._widths):
            if x < w or i == len(self._widths) - 1:
                return self.pick(i)
            x -= w

    def keyPressEvent(self, e) -> None:
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(e.key())
        self.pick(self._index() + step) if step else super().keyPressEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        p.setPen(QPen(color(accent().top, .8), 1) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 18))
        p.drawRoundedRect(r, 19, 19)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(lit())
        p.drawRoundedRect(QRectF(4 + self._x.value, 4, self._w.value, 30), 15, 15)
        p.setFont(font(13.5, True))
        x, now = 4.0, self._index()
        for i, ((_v, label), w) in enumerate(zip(self.options, self._widths)):
            p.setPen(INK if i == now else QColor(240, 247, 255, 190))
            p.drawText(QRectF(x, 4, w, 30), Qt.AlignmentFlag.AlignCenter, label)
            x += w


class Slider(QWidget):
    """A thin line with a knob. Says so while it moves, and once more when it's let go."""
    moving, changed = Signal(int), Signal(int)

    def __init__(self, value: int, name: str, width: int = 150, high: int = 100, step: int = 5, paint=None, low: int = 0) -> None:
        super().__init__()
        self.value, self.low, self.high, self._by, self._paint = value, low, high, step, paint
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(width, 26)

    def put(self, value: int) -> None:
        self.value = min(max(value, self.low), self.high)
        self.update()

    def _drag(self, e) -> None:
        value = self.low + (e.position().x() - 9) / (self.width() - 18) * (self.high - self.low)
        before = self.value
        self.put(round(value / self._by) * self._by if self.low else round(value))
        if self.value != before:
            self.moving.emit(self.value)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag(e)

    def mouseMoveEvent(self, e) -> None:
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._drag(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.changed.emit(self.value)

    def keyPressEvent(self, e) -> None:
        step = {Qt.Key.Key_Left: -self._by, Qt.Key.Key_Right: self._by, Qt.Key.Key_Home: -self.high, Qt.Key.Key_End: self.high}.get(e.key())
        if not step:
            return super().keyPressEvent(e)
        self.put(self.value + step)
        self.changed.emit(self.value)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        x, y = 9 + (self.width() - 18) * (self.value - self.low) / (self.high - self.low), self.height() / 2
        if self._paint:                         # the colours to choose from, along the line
            g = QLinearGradient(9, 0, self.width() - 9, 0)
            for n in range(25):
                g.setColorAt(n / 24, color(self._paint(n / 24 * self.high)))
            p.setBrush(g)
            p.drawRoundedRect(QRectF(4, y - 4.5, self.width() - 8, 9), 4.5, 4.5)
        else:
            p.setBrush(QColor(255, 255, 255, 38))
            p.drawRoundedRect(QRectF(7, y - 2, self.width() - 14, 4), 2, 2)
            p.setBrush(lit())
            p.drawRoundedRect(QRectF(7, y - 2, x - 7, 4), 2, 2)
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawEllipse(QPointF(x, y + 1), 8.6, 8.6)
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QPointF(x, y), 8, 8)
        if self._paint:
            p.setBrush(color(self._paint(self.value)))
            p.drawEllipse(QPointF(x, y), 5.6, 5.6)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(color(accent().top, .9), 1.5))
            p.drawEllipse(QPointF(x, y), 10.4, 10.4)


class Swatches(QWidget):
    """The colours that already have a name."""
    picked = Signal(int, int)
    STEP = 33

    def __init__(self, hue: int, vivid: int) -> None:
        super().__init__()
        self.setAccessibleName("Color")
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.STEP * len(PRESETS), 36)
        self.show_colour(hue, vivid)

    def show_colour(self, hue: int, vivid: int) -> None:
        self.now = next((i for i, (_n, h, v) in enumerate(PRESETS) if (h, v) == (hue, vivid)), -1)
        self.update()

    def pick(self, i: int) -> None:
        _name, hue, vivid = PRESETS[i % len(PRESETS)]
        self.show_colour(hue, vivid)
        self.picked.emit(hue, vivid)

    def mousePressEvent(self, e) -> None:
        self.pick(min(max(int(e.position().x() // self.STEP), 0), len(PRESETS) - 1))

    def keyPressEvent(self, e) -> None:
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(e.key())
        self.pick(self.now + step) if step else super().keyPressEvent(e)

    def event(self, e) -> bool:
        if e.type() == QEvent.Type.ToolTip and isinstance(e, QHelpEvent) and 0 <= e.x() < self.width():
            QToolTip.showText(e.globalPos(), PRESETS[e.x() // self.STEP][0], self)
            return True
        return super().event(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, (_name, hue, vivid) in enumerate(PRESETS):
            skin, c = moods(hue, vivid)[Mood.IDLE], QPointF(self.STEP * (i + .5), self.height() / 2)
            g = QLinearGradient(c.x(), c.y() - 11, c.x(), c.y() + 11)
            g.setColorAt(0, color(mix(skin.top, (1, 1, 1), .10)))
            g.setColorAt(1, color(mix(skin.top, skin.deep, .78)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(c, 10.5, 10.5)
            if i == self.now:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(FOAM, 1.8))
                p.drawEllipse(c, 14, 14)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(color(accent().top, .8), 1))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 17, 17)


class Moods(QWidget):
    """What the colour does to the rest of them."""
    SHOWN = ((Mood.IDLE, "Ready", {}), (Mood.LISTENING, "Listening", {"left": 1.2, "right": 1.2, "wave": .6}),
             (Mood.THINKING, "Thinking", {"look_x": .4, "look_y": -.5, "swirl": 1.0, "level": .6}), (Mood.ACTING, "Working", {"wave": .5, "level": .7}),
             (Mood.ASKING, "Asking", {"left": 1.2, "right": .84, "tilt": .15}), (Mood.DONE, "Done", {"happy": 1.0, "level": .75}))

    def __init__(self, bar_as: str = "ball") -> None:
        super().__init__()
        self.setFixedHeight(82)
        self._ball, self._drawn, self._as = None, (None, []), bar_as

    def wear(self, bar_as: str) -> None:
        self._as = bar_as
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 10))
        p.drawRoundedRect(QRectF(self.rect()), 14, 14)
        scale, side = self.devicePixelRatioF(), 34 * MARGIN
        px = round(side * scale / 2) * 2
        key = (px, self._as, tuple(SKINS.values()))
        if self._drawn[0] != key:               # it only moves when the colour does
            if self._ball is None or self._ball.size != px:
                self._ball = Ball(px)
            images = [wave.picture(mood, px, scale) for mood, *_ in self.SHOWN] if self._as == "waves" else []
            for mood, _label, look in self.SHOWN if self._as != "waves" else ():
                data = self._ball.draw(Look(top=SKINS[mood].top, deep=SKINS[mood].deep, glow=.55, **look), 1.7)
                images.append(QImage(data.data, px, px, px * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy())
            self._drawn = key, images
        step = self.width() / len(self.SHOWN)
        p.setFont(font(12))
        for i, (image, (_mood, label, _look)) in enumerate(zip(self._drawn[1], self.SHOWN)):
            x = step * (i + .5)
            p.drawImage(QRectF(x - side / 2, 31 - side / 2, side, side), image)
            p.setPen(QColor(240, 247, 255, 165))
            p.drawText(QRectF(x - step / 2, 55, step, 18), Qt.AlignmentFlag.AlignCenter, label)


class Meters(QWidget):
    """How full the two limits of a Claude plan are, whoever filled them."""
    NAMES = (("five_hour", "5 hours"), ("seven_day", "Week"))

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(34)
        self._full: dict = {}

    def show_limits(self, full: dict) -> None:
        self._full = full
        self.setAccessibleName(", ".join(f"{name} {full[key][0]:.0f}% used" for key, name in self.NAMES if key in full))
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        gap, shown = 28, [(name, self._full[key][0]) for key, name in self.NAMES if key in self._full]
        wide = (self.width() - gap) / 2
        for n, (name, used) in enumerate(shown):
            r = QRectF(n * (wide + gap), 0, wide, 20)
            p.setFont(font(12.5))
            p.setPen(QColor(240, 247, 255, 165))
            p.drawText(r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
            p.setPen(FOAM)
            p.drawText(r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{used:.0f}% used")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 32))
            p.drawRoundedRect(QRectF(r.left(), 24, wide, 6), 3, 3)
            p.setBrush(QColor(255, 128, 110) if used >= 90 else lit())
            if used > 0:
                p.drawRoundedRect(QRectF(r.left(), 24, max(wide * min(used, 100) / 100, 6), 6), 3, 3)


class KeyBox(Action):
    """Click it, press a shortcut."""
    changed = Signal(str)
    NAMES = {Qt.Key.Key_Space: "space", Qt.Key.Key_Tab: "tab", Qt.Key.Key_Insert: "insert", Qt.Key.Key_Home: "home", Qt.Key.Key_End: "end",
             Qt.Key.Key_PageUp: "pageup", Qt.Key.Key_PageDown: "pagedown", Qt.Key.Key_Pause: "pause"}

    def __init__(self, combo: str, off: bool = False) -> None:
        super().__init__("Ctrl+Shift+PageDown")
        self.setText(self._nice(combo))
        self._combo, self._recording, self._off = combo, False, off
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.clicked.connect(self._record)

    @staticmethod
    def _nice(combo: str) -> str:
        return "+".join(x.capitalize() if len(x) > 1 else x.upper() for x in combo.split("+")) or "None"

    def show_combo(self, combo: str) -> None:
        self._combo, self._recording = combo, False
        self.setText(self._nice(combo))

    def _record(self) -> None:
        self._recording = True
        self.setText("Delete for none…" if self._off and self._combo else "Press the keys…")

    def keyPressEvent(self, e) -> None:
        if not self._recording:
            return super().keyPressEvent(e)
        key, mods = e.key(), e.modifiers()
        if key == Qt.Key.Key_Escape:
            return self.show_combo(self._combo)
        if self._off and key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.show_combo("")
            return self.changed.emit("")
        if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
            name = f"f{key - Qt.Key.Key_F1 + 1}"
        elif Qt.Key.Key_A <= key <= Qt.Key.Key_Z or Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            name = chr(key).lower()
        else:
            name = self.NAMES.get(key, "")
        parts = [n for n, m in (("ctrl", Qt.KeyboardModifier.ControlModifier), ("alt", Qt.KeyboardModifier.AltModifier),
                                ("shift", Qt.KeyboardModifier.ShiftModifier), ("win", Qt.KeyboardModifier.MetaModifier)) if mods & m]
        if name and (parts and parts != ["shift"] or name[0] == "f" and len(name) > 1):
            self.show_combo("+".join([*parts, name]))
            self.changed.emit(self._combo)

    def focusOutEvent(self, e) -> None:
        self.show_combo(self._combo)
        super().focusOutEvent(e)


class Drop(QComboBox):
    def __init__(self, items: list[tuple[str, str]], value: str, name: str, width: int = 250) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setFont(font(13.5))
        self.setView(QListView())
        self.view().setFont(self.font())        # or the list comes in Windows' own
        self.view().window().setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        self.view().window().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(width, 38)
        self.fill(items, value)

    def fill(self, items: list[tuple[str, str]], value: str) -> None:
        self.blockSignals(True)
        self.clear()
        for v, label in items:
            self.addItem(label, v)
        self.setCurrentIndex(max(0, self.findData(value)))
        self.blockSignals(False)

    def wheelEvent(self, e) -> None:
        e.ignore()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(240, 247, 255, 170), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - 18, self.height() / 2
        p.drawPolyline([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)])


class Tab(Drawn):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFixedHeight(34)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(accent().top, .15) if on else QColor(255, 255, 255, int(16 * self.hover.value)))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(FOAM if on else QColor(240, 247, 255, 165))
        p.setFont(font(13.5, True))
        p.drawText(r.adjusted(14, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.text())
        self.ring(p, r.adjusted(1, 1, -1, -1), 10)


def beside(*widgets: QWidget) -> QWidget:
    both = QWidget()
    line = QHBoxLayout(both)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(8)
    for widget in widgets:
        line.addWidget(widget)
    return both


def words(text: str, size: float, bold: bool = False, dim: bool = False, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setFont(font(size, bold))
    label.setProperty("dim", dim)
    label.setWordWrap(wrap)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def empty(box: QLayout) -> None:
    while (item := box.takeAt(0)) is not None:
        item.widget().deleteLater()


class Short(QLabel):
    """One line of small print, with "…" where there is no more room."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setFont(font(12.5))
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setPen(QColor(240, 247, 255, 150))
        p.setFont(self.font())
        line = QFontMetricsF(self.font()).elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, line)


class Picture(Drawn):
    """A button that is only a small picture."""

    def __init__(self, icon: str, name: str, call=None) -> None:
        super().__init__()
        self.icon = icon
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setFixedSize(32, 32)
        if call:
            self.clicked.connect(lambda: call())

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r, h = QRectF(self.rect()).adjusted(1, 1, -1, -1), self.hover.value
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, int(30 * h)))
        p.drawEllipse(r)
        draw_icon(p, self.icon, r.center(), lit(.2) if self.icon == "check" else QColor(240, 247, 255, int(150 + 105 * h)))
        self.ring(p, r.adjusted(.5, .5, -.5, -.5), 15)


class Copy(Picture):
    """Puts a text on the clipboard, and shows for a moment that it did."""

    def __init__(self, text: str) -> None:
        super().__init__("copy", "Copy", lambda: (QGuiApplication.clipboard().setText(text), self._show("check"), self._done.start()))
        self._done = QTimer(self)
        self._done.setSingleShot(True)
        self._done.setInterval(1600)
        self._done.timeout.connect(lambda: self._show("copy"))

    def _show(self, icon: str) -> None:
        self.icon = icon
        self.update()

    @property
    def done(self) -> bool:
        return self.icon == "check"


class Thing(QFrame):
    """One of many in a list: words on the left, small buttons on the right."""

    def __init__(self, *buttons: QWidget) -> None:
        super().__init__()
        self.setObjectName("thing")
        line = QHBoxLayout(self)
        line.setContentsMargins(14, 10, 8, 11)
        line.setSpacing(2)
        self.text = QVBoxLayout()
        self.text.setSpacing(3)
        line.addLayout(self.text, 1)
        line.addSpacing(6)
        for button in buttons:
            line.addWidget(button)


class Said(Thing):
    """One answer: what it was for, when that was, and its words."""

    def __init__(self, reply, say) -> None:
        super().__init__(Picture("speak", "Say it again", lambda: say(reply.said)), Copy(reply.said))
        head = QHBoxLayout()
        head.addWidget(Short(reply.asked), 1)
        head.addWidget(words(time_of(datetime.fromtimestamp(reply.at)), 12.5, False, True))
        self.text.addLayout(head)
        answer = words(reply.said, 13.5, wrap=True)
        answer.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if not reply.ok:
            answer.setStyleSheet("color:rgb(255,160,160)")
        self.text.addWidget(answer)


class Idea(Drawn):
    """Something to say. A click puts it into the bar at the top of the screen."""

    def __init__(self, text: str, call) -> None:
        super().__init__(text)
        self.setToolTip("Try it")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(34)
        self.clicked.connect(lambda: call(text))

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r, h = QRectF(self.rect()).adjusted(1, 1, -1, -1), self.hover.value
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, int(11 + 20 * h)))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(QColor(240, 247, 255, int(205 + 50 * h)))
        p.setFont(font(13))
        line = QFontMetricsF(p.font()).elidedText(self.text(), Qt.TextElideMode.ElideRight, r.width() - 40)
        p.drawText(r.adjusted(12, 0, -28, 0), Qt.AlignmentFlag.AlignVCenter, line)
        if h > .02:
            draw_icon(p, "try", QPointF(r.right() - 16, r.center().y()), color(mix(accent().top, (1, 1, 1), .2), h))
        self.ring(p, r.adjusted(1, 1, -1, -1), 9)


class Search(QLineEdit):
    """A field with a small looking glass in it."""

    def __init__(self, hint: str) -> None:
        super().__init__()
        self.setPlaceholderText(hint)
        self.setAccessibleName(hint)
        self.setFont(font(13.5))
        self.setFixedHeight(36)
        self.setTextMargins(20, 0, 0, 0)
        self.setClearButtonEnabled(False)

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_icon(p, "search", QPointF(19, self.height() / 2), QColor(240, 247, 255, 130))
