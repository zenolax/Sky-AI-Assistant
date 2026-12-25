"""The window the hands are tested on. Runs as its own program, writes down everything that happens to it.

    python hands_window.py LOG COMMANDS [x y]

LOG gets one JSON object per line. Lines appended to COMMANDS are carried out: "hang 3" freezes it, "title New"
renames it, "state" writes down where everything is, "cover" opens a second top-level window, "quit" ends it.
"""
import json
import sys
import time

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QListWidget, QMainWindow,
                               QPlainTextEdit, QPushButton, QRadioButton, QWidget)

log_path, command_path = sys.argv[1], sys.argv[2]
place = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (90, 40)
log = open(log_path, "a", encoding="utf-8")


def note(what: str, **more) -> None:
    log.write(json.dumps({"what": what, "at": time.time(), **more}) + "\n")
    log.flush()


class Canvas(QWidget):
    """Writes down every mouse event it gets."""
    def _mouse(self, what, e):
        note(what, x=int(e.globalPosition().x()), y=int(e.globalPosition().y()), button=e.button().name,
             held=str(e.buttons().value), mods=str(e.modifiers().value))
    def mousePressEvent(self, e): self._mouse("press", e)
    def mouseReleaseEvent(self, e): self._mouse("release", e)
    def mouseMoveEvent(self, e): self._mouse("drag", e)
    def mouseDoubleClickEvent(self, e): self._mouse("double", e)
    def wheelEvent(self, e): note("wheel", dx=e.angleDelta().x(), dy=e.angleDelta().y())


class Ear(QObject):
    """Hears Escape, wherever it goes."""
    def eventFilter(self, _, e):
        if e.type() == QEvent.Type.KeyPress and e.key() == Qt.Key.Key_Escape:
            note("escape")
        return False


app = QApplication(sys.argv)
app.setStyle("Fusion")
ear = Ear()
app.installEventFilter(ear)
window = QMainWindow()
window.setWindowTitle("Hands test window")
window.setGeometry(*place, 900, 600)
body = QWidget()
window.setCentralWidget(body)
named = {}


def put(widget, name, x, y, w, h, label=None):
    widget.setParent(body)
    widget.setObjectName(name)
    widget.setGeometry(x, y, w, h)
    if label:
        widget.setAccessibleName(label)
    named[name] = widget
    return widget


put(QLabel("Welcome to the test window"), "welcome", 20, 10, 240, 20)
for n, (name, text) in enumerate({"one": "Press me", "two": "Second button", "off": "Can't touch this", "icon": ""}.items()):
    button = put(QPushButton(text), name, 20 + n * 150, 40, 130, 30)
    button.clicked.connect(lambda _=False, name=name: note("clicked", name=name))
named["off"].setEnabled(False)
named["icon"].setToolTip("Refresh the list")
named["icon"].setAccessibleDescription("Refresh the list")
remember = put(QCheckBox("Remember me"), "remember", 20, 90, 130, 22); remember.setChecked(True)
reports = put(QCheckBox("Send reports"), "reports", 170, 90, 130, 22)
for box in (remember, reports):
    box.toggled.connect(lambda on, name=box.objectName(): note("toggled", name=name, on=on))
put(QRadioButton("Small"), "small", 320, 90, 90, 22)
put(QRadioButton("Large"), "large", 420, 90, 90, 22).setChecked(True)
put(QLabel("Your name"), "name_label", 20, 130, 90, 24)
edit = put(QLineEdit("Ada"), "name", 120, 130, 200, 24, "Your name")
edit.textChanged.connect(lambda t: note("name", text=t))
secret = put(QLineEdit("hunter2"), "secret", 340, 130, 200, 24, "Password")
secret.setEchoMode(QLineEdit.EchoMode.Password)
combo = put(QComboBox(), "colour", 560, 130, 120, 24, "Colour")
combo.addItems(["Red", "Green", "Blue"])
combo.currentTextChanged.connect(lambda t: note("colour", text=t))
notes = put(QPlainTextEdit(), "notes", 20, 170, 300, 160, "Notes")
notes.setTabChangesFocus(False)
rows = put(QListWidget(), "rows", 340, 170, 200, 160, "Rows")
rows.addItems([f"Row {n}" for n in range(1, 201)])
rows.currentTextChanged.connect(lambda t: note("row", text=t))
rows.verticalScrollBar().valueChanged.connect(lambda v: note("scrolled", to=v))
canvas = put(Canvas(), "canvas", 20, 350, 840, 200)
canvas.setStyleSheet("background: #dde8ff")
canvas.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

menu = window.menuBar().addMenu("&File")
for text, keys in (("New thing", "Ctrl+N"), ("Save thing", "Ctrl+Shift+S"), ("Zoom in", "Ctrl++")):
    action = QAction(text, window)
    action.setShortcut(QKeySequence(keys))
    action.triggered.connect(lambda _=False, text=text: note("action", name=text))
    menu.addAction(action)

seen = 0
extra = []


def darken() -> None:
    canvas.setStyleSheet("background: #202020")
    note("dark")


def commands() -> None:
    global seen
    try:
        lines = open(command_path, encoding="utf-8").read().splitlines()
    except OSError:
        return
    for line in lines[seen:]:
        seen += 1
        word, _, rest = line.partition(" ")
        if word == "hang":
            note("hanging"); time.sleep(float(rest)); note("awake")
        elif word == "title":
            window.setWindowTitle(rest)
        elif word == "state":
            places = {}
            for name, widget in named.items():
                corner = widget.mapToGlobal(QPoint(0, 0))
                places[name] = [corner.x(), corner.y(), corner.x() + widget.width(), corner.y() + widget.height()]
            note("state", places=places, notes=notes.toPlainText(), name=edit.text(), secret=secret.text(),
                 buttons=app.mouseButtons().value, mods=app.queryKeyboardModifiers().value,
                 row=rows.verticalScrollBar().value(), focus=app.focusWidget().objectName() if app.focusWidget() else "")
        elif word == "clear":
            notes.clear(); edit.setText(""); note("cleared")
        elif word == "late":                    # the button "Press me" turns the drawing area dark, but takes its time
            named["one"].clicked.connect(lambda wait=int(rest): QTimer.singleShot(wait, darken)); note("armed")
        elif word == "focus":
            named[rest].setFocus(); note("focused", name=rest)
        elif word == "cover":
            other = QWidget(); other.setWindowTitle("Second window"); other.setGeometry(200, 100, 300, 200)
            other.show(); other.activateWindow(); extra.append(other); note("covered")
        elif word == "uncover":
            extra.pop().close(); window.activateWindow(); note("uncovered")
        elif word == "minimise":
            window.showMinimized(); note("minimised")
        elif word == "quit":
            app.quit()


timer = QTimer(); timer.timeout.connect(commands); timer.start(30)
window.show()
window.activateWindow()
QTimer.singleShot(300, lambda: note("ready"))
app.exec()
