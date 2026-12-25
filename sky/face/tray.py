"""The icon next to the clock, and the menu behind every right click."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QCursor, QGuiApplication, QIcon, QImage, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import wave, winlook
from .ball import MARGIN, Ball, Look
from .theme import PLAIN, accent, css, font


def icon(size: int = 256, look_as: str = "ball") -> QIcon:
    """The ball itself, cropped tight, or five bars."""
    out, look, white = QIcon(), Look(top=accent().top, deep=accent().deep, glow=0, level=.46), winlook.light_taskbar()
    for px in (16, 20, 24, 32, 48, 64, size):
        if look_as == "waves":
            out.addPixmap(QPixmap.fromImage(wave.small(px, accent().top, accent().deep, white)))
            continue
        big = round(px * MARGIN / 2) * 2 + 2
        data = Ball(big).draw(look, 1.7)
        image = QImage(data.data, big, big, big * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
        edge = (big - px) // 2
        out.addPixmap(QPixmap.fromImage(image.copy(edge, edge, px, px)))
    return out


class Menu(QMenu):
    """Looks like the rest of it, and nothing gets in front of it."""

    def __init__(self, app) -> None:
        super().__init__()
        self._app = app
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFont(font(13.5))
        field = app.pill.field
        self._edits = [self._add("Cut", field.cut), self._add("Copy", field.copy), self._add("Paste", field.paste), self.addSeparator()]
        self._ask = self._add("Ask for something", app.summon)
        self._name = self._add("Listen for “Sky”", app.wake_up)
        self._name.setCheckable(True)
        self._stay = self._add("Keep listening", app.stay)
        self._stay.setCheckable(True)
        self._dance = self._add("Dance", app.dance)
        self._dance.setCheckable(True)
        self._write = self._add("Take dictation", app.dictate)
        self._add("Settings", app.open_settings)
        self.addSeparator()
        self._add("Quit", app.quit)
        self.aboutToShow.connect(self._prepare)
        self._on_field = False
        self._watch = QTimer(self)
        self._watch.timeout.connect(self._look_around)
        self.aboutToHide.connect(self._watch.stop)
        self.dress()

    def _add(self, label: str, call) -> QAction:
        action = self.addAction(label)
        action.triggered.connect(lambda on=False: call(on) if action.isCheckable() else call())
        return action

    def dress(self) -> None:
        top, clear = accent().top, self._app.settings.see_settings / 100
        self.setStyleSheet(f"""
QMenu{{background:rgba(18,21,31,{255 * (1 - (1 - PLAIN) * clear):.0f});border:1px solid rgba(255,255,255,34);border-radius:12px;padding:6px}}
QMenu::item{{color:rgb(240,247,255);padding:7px 28px 7px 14px;border-radius:7px;background:transparent}}
QMenu::item:selected{{background:{css(top, .17)}}}
QMenu::item:disabled{{color:rgba(240,247,255,90)}}
QMenu::indicator{{width:13px;height:13px;margin-left:8px;border:1px solid rgba(255,255,255,90);border-radius:4px}}
QMenu::indicator:checked{{background:{css(top)};border-color:{css(top)}}}
QMenu::separator{{height:1px;background:rgba(255,255,255,22);margin:6px 8px}}""")

    def _prepare(self) -> None:
        field, s = self._app.pill.field, self._app.settings
        for action in self._edits:
            action.setVisible(self._on_field)
        for action in self._edits[:2]:
            action.setEnabled(field.hasSelectedText())
        self._edits[2].setEnabled(bool(QGuiApplication.clipboard().text()))
        self._ask.setVisible(not self._app.pill.is_open)
        self._name.setVisible(s.ears)
        self._name.setChecked(s.wake)
        self._stay.setVisible(s.ears)
        self._write.setVisible(s.ears and not self._app.busy)
        self._write.setText("Stop dictation" if self._app.dictation else "Take dictation")
        self._stay.setChecked(self._app.staying)
        self._dance.setChecked(self._app.music is not None)
        self._watch.start(30)

    def open(self, spot: QPoint, on_field: bool = False) -> None:
        self._on_field = on_field
        self.popup(spot)
        self._on_field = False

    def _look_around(self) -> None:
        """Windows doesn't tell us about clicks and keys that go to other programs."""
        if winlook.mouse_down() and not self.geometry().contains(QCursor.pos()) or winlook.escape_down():
            self.close()
        else:
            winlook.keep_on_top(self, over_everything=True)     # the taskbar likes to be in front, too


class Tray(QSystemTrayIcon):
    def __init__(self, app) -> None:
        super().__init__(icon(look_as=app.settings.tray_as))
        self._app = app
        self.setToolTip("Sky")
        self.menu = Menu(app)
        self.setContextMenu(self.menu)
        app.show_menu = self.menu.open
        self._later = QTimer(self)          # drawing all sizes of the icon takes a moment
        self._later.setSingleShot(True)
        self._later.setInterval(300)
        self._later.timeout.connect(self._dress)
        app.dressed.connect(self._later.start)
        self.activated.connect(lambda why: app.tray_clicked() if why == QSystemTrayIcon.ActivationReason.Trigger else None)

    def _dress(self) -> None:
        self.menu.dress()
        self.setIcon(icon(look_as=self._app.settings.tray_as))
        QGuiApplication.setWindowIcon(self.icon())
