"""The settings window. Same glass, same ball. Changes apply at once; there is no Save button."""
from __future__ import annotations

import math
import time
from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QLayout, QStackedWidget, QVBoxLayout, QWidget

from . import hats, winlook
from .ball import MARGIN, Ball, Look
from .pages import GROUPS, Pages
from .theme import FOAM, PLAIN, accent, color, font
from .widgets import Drawn, Tab, sheet, words
from .. import memory, routines

W, H, SIDE = 780, 640, 200
LEAST = 470                 # its height on a small screen


class SettingsWindow(Pages, QWidget):
    _call = Signal(object)

    def __init__(self, app) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.app = app
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Sky settings")
        self.high = min(max(QGuiApplication.primaryScreen().availableGeometry().height() - 16, LEAST), H)
        self.tight = (H - self.high) / (H - LEAST)          # 0 with plenty of room, 1 with the least there may be
        self.setFixedSize(W + 48, self.high + 48)
        self.setStyleSheet(sheet())
        self._frosted, self._seen = False, True
        self._still = None                      # what doesn't change from one picture to the next
        self._least, self._painted = PLAIN, 0.0 # how dark the glass is, and when that was
        if app.backdrop:
            app.backdrop.changed.connect(self._glass_changed)
        self._dress = QTimer(self)              # style sheets take their time, so not on every step of a slider
        self._dress.setSingleShot(True)
        self._dress.setInterval(200)
        self._dress.timeout.connect(lambda: self.setStyleSheet(sheet()))
        app.dressed.connect(self._dressed)
        app.replied.connect(self._another_reply)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._call.connect(lambda f: f())
        self._drag = None
        self._ball, self._look = None, Look()
        self._big, self._eyes = 76 - 32 * self.tight, 78 - 40 * self.tight      # how big the ball is, and where
        self._face, self._beat = None, False
        self._begun = time.monotonic()

        outer = QHBoxLayout(self)
        outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.setSpacing(0)
        side = QVBoxLayout()
        side.setContentsMargins(16, round(152 - 66 * self.tight), 12, round(16 - 8 * self.tight))
        side.setSpacing(2)
        self.pages = QStackedWidget()
        self._tabs, self._names = [], []
        for group in GROUPS:
            side.addSpacing(10 if self._tabs else 0)
            for name, build in group:
                tab = Tab(name)
                tab.clicked.connect(lambda _c, i=len(self._tabs): self.go(i))
                tab.setFixedSize(SIDE - 28, round(34 - 5 * self.tight))
                self._tabs.append(tab)
                self._names.append(name)
                side.addWidget(tab)
                page = QWidget()
                box = QVBoxLayout(page)
                box.setContentsMargins(30, 30, 30, 24)
                box.setSpacing(20)
                box.addWidget(words(name, 22, True))
                getattr(self, build)(box)
                box.addStretch()
                self.pages.addWidget(self._scrolling(page))         # on a small screen, or with a lot to say
        side.addStretch()
        outer.addLayout(side)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.pages)
        self.toast = words("", 13, False, True)
        self.toast.setContentsMargins(30, 0, 30, 20)
        right.addWidget(self.toast)
        outer.addLayout(right, 1)

        close = Drawn("", self)
        close.setAccessibleName("Close")
        close.setGeometry(W + 24 - 46, 24 + 14, 32, 32)
        close.paintEvent = lambda _e, b=close: self._cross(b)
        close.clicked.connect(self.hide)
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._breathe)

    def hasHeightForWidth(self) -> bool:
        """No, the window is as big as it is. Otherwise Qt makes room for what is in it as soon as somebody moves it, and Windows
        doesn't take any new picture from a window that has another size than the picture."""
        return False

    def present(self, page: str = "") -> None:
        self.go(self._names.index(page) if page else self.pages.currentIndex())
        g = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).availableGeometry()
        if not self.isVisible():
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def go(self, i: int) -> None:
        self._tabs[i].setChecked(True)
        self.pages.setCurrentIndex(i)
        self.toast.clear()
        self._each_second.stop()
        self._show_learned()
        if self._shows("Replies"):
            self._show_replies()
            self._place.setValue(0)
        elif self._shows("Reminders"):
            self._show_reminders()
            self._each_second.start()

    def _show_learned(self) -> None:
        """It may have learned something since, unless somebody is writing there right now."""
        if self._shows("Memory") and not self._noted.isActive():
            self._show_lines(self.notes, memory.lines())
        elif self._shows("Routines") and not self._stepped.isActive():
            self._show_lines(self.steps, routines.lines())

    def _shows(self, name: str) -> bool:
        return self.pages.currentIndex() == self._names.index(name)

    def ui(self, call) -> None:
        self._call.emit(call)

    def _set(self, **changes) -> None:
        complaint = self.app.apply(replace(self.app.settings, **changes))
        self.toast.setText(complaint)
        self._watch_behind()
        if complaint:
            self.keys.show_combo(self.app.settings.hotkey)
            self.dictates.show_combo(self.app.settings.dictate_key)

    # --- window ---

    def _dressed(self) -> None:
        """Other colours."""
        s = self.app.settings
        self.swatches.show_colour(s.hue, s.vivid)
        self._watch_behind()
        self._dress.start()
        for each in self.findChildren(QWidget):
            each.update()
        self.update()

    def showEvent(self, _e) -> None:
        self._anim.start(16)
        self._watch_behind()

    def hideEvent(self, _e) -> None:
        self._anim.stop()
        self._each_second.stop()
        if self._noted.isActive():
            self._keep_notes()
        if self._stepped.isActive():
            self._keep_routines()
        if self.app.backdrop:
            self.app.backdrop.watch(self)

    def _watch_behind(self) -> None:
        """Only see-through glass has to know what is there."""
        s = self.app.settings
        self._frosted = s.see_settings > 0 and bool(self.app.backdrop)
        hide = self._frosted and s.hide_from_capture
        self._seen = not (winlook.hide_from_capture(self, hide) and hide)
        if not self._frosted and self.app.backdrop:
            self.app.backdrop.watch(self)

    def _glass_changed(self) -> None:
        if self._frosted and self.isVisible():
            self.update()

    def moveEvent(self, e) -> None:
        super().moveEvent(e)
        self._glass_changed()               # what is behind it has changed, too

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.hide()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e) -> None:
        self._drag = None

    def _breathe(self) -> None:
        p = self.mapFromGlobal(QCursor.pos())
        dx, dy = p.x() - (24 + SIDE / 2), p.y() - (24 + self._eyes)
        far = (dx * dx + dy * dy) ** .5 or 1
        pull = min(far / 220, 1) * .9
        k = self._look
        k.look_x += (dx / far * pull - k.look_x) * .2
        k.look_y += (dy / far * pull - k.look_y) * .2
        k.top, k.deep = accent().top, accent().deep
        t = (time.monotonic() - self._begun) % 4.3
        k.left = k.right = max(abs(t / .17 * 2 - 1), .05) if t < .17 else 1.0
        self._beat = not self._beat
        if self._beat:                      # it takes longer to draw than everything else in the window
            self._draw_face()
            self.update(24, 24, SIDE, 160)

    def _draw_face(self) -> None:
        px = round(self._big * MARGIN * self.devicePixelRatioF() / 2) * 2
        if self._ball is None or self._ball.size != px:
            self._ball = Ball(px)
        data = self._ball.draw(self._look, time.monotonic() - self._begun)
        self._face = QImage(data.data, px, px, px * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()

    def _cross(self, b: Drawn) -> None:
        p = QPainter(b)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, int(12 + 34 * b.hover.value)))
        p.drawEllipse(QRectF(b.rect()).adjusted(1, 1, -1, -1))
        p.setPen(QPen(FOAM, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(12, 12), QPointF(20, 20))
        p.drawLine(QPointF(20, 12), QPointF(12, 20))
        b.ring(p, QRectF(b.rect()).adjusted(1.5, 1.5, -1.5, -1.5), 15)

    def _picture(self, paint) -> QImage:
        """As big as the window, painted once."""
        scale = self.devicePixelRatioF()
        image = QImage(round(self.width() * scale), round(self.height() * scale), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(scale)
        image.fill(0)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint(p, QRectF(24, 24, W, self.high))
        p.end()
        return image

    def _draw_shadow(self, p: QPainter, r: QRectF) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(20):
            p.setBrush(QColor(0, 0, 0, 5))
            p.drawRoundedRect(r.adjusted(-i, -i + 5, i, i + 5 if i < 18 else i), 24 + i, 24 + i)

    def _draw_lid(self, p: QPainter, r: QRectF) -> None:
        """What lies on the glass: the light of the ball, a shade between the two sides, and the edge."""
        shape = QPainterPath()
        shape.addRoundedRect(r, 24, 24)
        p.setClipPath(shape)
        spill = QRadialGradient(QPointF(24 + SIDE / 2, 24 + self._eyes), 260)
        spill.setColorAt(0, color(accent().top, .17))
        spill.setColorAt(.45, color(accent().deep, .08))
        spill.setColorAt(1, color(accent().deep, 0))
        p.fillRect(r, spill)
        p.fillRect(QRectF(24 + SIDE, 24, W - SIDE, self.high), QColor(255, 255, 255, 6))
        p.setClipping(False)
        edge = QLinearGradient(r.topLeft(), r.bottomLeft())
        edge.setColorAt(0, QColor(255, 255, 255, 46))
        edge.setColorAt(1, QColor(255, 255, 255, 16))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(edge, 1))
        p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), 23.5, 23.5)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        r, scale = QRectF(24, 24, W, self.high), self.devicePixelRatioF()
        if self._still is None or self._still[0] != (scale, accent()):
            self._still = (scale, accent()), self._picture(self._draw_shadow), self._picture(self._draw_lid)
        p.drawImage(QPointF(0, 0), self._still[1])
        shape = QPainterPath()
        shape.addRoundedRect(r, 24, 24)
        p.setClipPath(shape)
        clear = self.app.settings.see_settings / 100
        least = self.app.backdrop.paint(p, self, r, self._seen) if self._frosted else None
        now, want = time.monotonic(), PLAIN if least is None else max(least, .3)
        self._least += (want - self._least) * (1 - math.exp(-min(now - self._painted, 1.0) * 7))
        self._painted = now
        a = 255 * (1 + (self._least - 1) * clear)       # as clear as words can stand
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, QColor(19, 22, 33, int(a)))
        g.setColorAt(1, QColor(11, 13, 20, int(a)))
        p.fillRect(r, g)
        p.setClipping(False)
        p.drawImage(QPointF(0, 0), self._still[2])

        side = self._big * MARGIN
        if self._face is None:
            self._draw_face()
        p.drawImage(QRectF(24 + SIDE / 2 - side / 2, 24 + self._eyes - 6 - side / 2, side, side), self._face)
        hats.draw(p, self.app.hat, QPointF(24 + SIDE / 2, 24 + self._eyes - 6), self._big / 2)
        p.setPen(FOAM)
        p.setFont(font(16, True))
        p.drawText(QRectF(24, 24 + 116 - 56 * self.tight, SIDE, 24), Qt.AlignmentFlag.AlignCenter, "Sky")
