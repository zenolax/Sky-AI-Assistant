"""The whole program on Windows: press the shortcut, type a wish into the ball, watch it work another program, and dance.

The model is a script; everything else is real: hotkey, orb, focus, controls, mouse, keyboard, stop.
"""
import os
import re
import sys
import tempfile
import threading
import time

os.environ["SKY_HOME"] = tempfile.mkdtemp()             # somebody may be using Sky on this PC
sys.path.insert(0, __file__.rsplit("tests", 1)[0])
from tests.win.hands_common import TestWindow, until

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from sky.app import App
from sky.config import Settings
from sky.contracts import Mood
from sky.face.tray import Tray
from sky.hands.windows import make_dpi_aware
from tests.fakes import FakeServer

make_dpi_aware()
window = TestWindow(140, 110)
seen = []


def model(body):
    """Reads the list of controls like a model would and picks from it."""
    text = "\n".join(part["text"] for m in body["messages"] for part in (m["content"] if isinstance(m["content"], list) else [{"text": m["content"]}]) if "text" in part)
    if body.get("max_tokens") == 1:
        return {"thought": "", "do": {"action": "done", "summary": ""}}
    if "finished" in str(body.get("response_format")):
        return {"finished": True, "missing": ""}
    ids = {name: int(n) for n, name in re.findall(r"\[(\d+)\] [a-z ]+ \"([^\"]*)\"", text)}
    seen.append(ids)
    step = len(seen)
    if step == 1:
        return {"thought": "Fill in the box", "plan": ["type", "press"], "do": {"action": "type", "id": ids["Your name"], "text": "Sky was here", "clear": True, "enter": False}}
    if step == 2:
        return {"thought": "Press it", "do": {"action": "click", "id": ids["Press me"], "kind": "left"}}
    return {"thought": "Done", "do": {"action": "done", "summary": "Filled in the form and pressed the button."}}


qt = QApplication(sys.argv[:1])
qt.setQuitOnLastWindowClosed(False)
result = {}
with FakeServer(model) as server:
    app = App(Settings(brain="local", brain_url=server.url, hide_from_capture=False))
    app.desktop._reader.limit = 25          # Wine is slow at listing controls
    Tray(app).show()
    app.start(False)
    cards = []
    show = app.pill.show_card
    app.pill.show_card = lambda c: (cards.append((c.mood.value, c.title)), show(c))

    def user():
        """What the person does, from outside, with real key presses."""
        hands = app.desktop.__class__(app.control.__class__(), Settings())
        time.sleep(2)
        window.front()
        time.sleep(.5)
        hands.press("ctrl+alt+b")
        result["opened"] = bool(until(lambda: app.pill.field.isVisible() and app.pill.isActiveWindow(), 8))
        time.sleep(.6)
        app.ui(lambda: app.pill.field.setFocus())
        time.sleep(.2)
        import ctypes
        for ch in "fill it in":             # not through type_text: that refuses to type into our own window
            code = ctypes.windll.user32.VkKeyScanW(ord(ch)) & 0xFF
            for up in (0, 2):
                ctypes.windll.user32.keybd_event(code, 0, up, 0)
            time.sleep(.03)
        time.sleep(.4)
        result["typed"] = app.pill.field.text()
        for up in (0, 2):
            ctypes.windll.user32.keybd_event(0x0D, 0, up, 0)
        until(lambda: app.busy, 5)
        result["finished"] = bool(until(lambda: not app.busy, 90))
        time.sleep(2)
        result["window"] = window.state()
        app.ui(app.dance)
        result["dances"] = bool(until(lambda: app.pill._dancer.out, 5))
        time.sleep(2)
        app.ui(lambda: result.update(at=app.pill.mapToGlobal((app.pill._dancer.body().center() + app.pill._stage()).toPoint())))
        until(lambda: "at" in result, 2)
        at = result.pop("at")
        ctypes.windll.user32.SetCursorPos(at.x(), at.y())
        time.sleep(.3)
        for button in (2, 4):                   # the left one, down and up
            ctypes.windll.user32.mouse_event(button, 0, 0, 0, 0)
            time.sleep(.05)
        result["bows when clicked"] = bool(until(lambda: app.music is None, 3) and until(lambda: not app.pill._dancer.out, 4))
        app.ui(app.quit)
    threading.Thread(target=user, daemon=True).start()
    QTimer.singleShot(150_000, qt.quit)
    qt.exec()
state = result.pop("window", {})
print(result)
print("cards:", cards)
print("name box:", state.get("name"), "| password box untouched:", state.get("secret") == "hunter2", "| pressed:", [e["name"] for e in window.events("clicked")])
window.close()
