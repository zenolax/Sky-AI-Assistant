"""The real glue, the real agent, the real judge and a real conversation with pretend brains, on a pretend PC."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

import sky.app as appmod
from sky.config import Settings
from sky.contracts import Mood
from tests.fakes import FakeDesktop, FakeServer, do
from tests.test_app import System, ask_for, card, until


@pytest.fixture
def start(monkeypatch, tmp_path):
    qt = QApplication.instance() or QApplication([])
    monkeypatch.setattr("sky.config.HOME", tmp_path)
    made = []

    def build(settings, *programs):
        system = System()
        def desktop(control, _settings, _cover):
            system.pc = FakeDesktop(control, *programs)
            system.pc.warm_up = lambda: None
            return system.pc
        system.desktop = desktop
        a = appmod.App(settings, system)
        a.qt = qt
        a._warm_up = lambda: None               # it would use up the first scripted answer
        a.start(False)
        made.append(a)
        return a
    yield build
    for a in made:
        a.stop()
        a.forget_brain()
        a._jobs.put(None)
        a.pill.close()


def test_notepad_with_a_local_brain(start):
    script = [{"thought": "Open it", "plan": ["open Notepad", "type"], "do": {"action": "open_app", "name": "Notepad"}},
              do("type", id=0, text="milk, eggs", clear=False, enter=False), do("done", summary="Your list is in Notepad."),
              {"finished": True, "missing": ""}]
    with FakeServer(script) as server:
        app = start(Settings(brain="local", brain_url=server.url))
        ask_for(app, "write my shopping list in notepad")
        until(app, lambda: not app.busy, 15)
        assert card(app).mood == Mood.DONE and "list is in Notepad" in card(app).title, card(app)
        assert "milk, eggs" in str(vars(app.system.pc))


@pytest.mark.parametrize("button, sent", [("0", ["on my way"]), ("1", [])])
def test_nothing_is_sent_without_a_yes(start, button, sent):
    script = [{"thought": "Write it", "plan": ["type", "send"], "do": {"action": "type", "id": 9, "text": "on my way", "clear": False, "enter": False}},
              do("click", id=10, kind="left"), do("done", summary="Finished."), {"finished": True, "missing": ""}, do("done", summary="Finished.")]
    with FakeServer(script) as server:
        app = start(Settings(brain="local", brain_url=server.url, ask_before="risky"), "discord")
        ask_for(app, "tell them I'm on my way")
        until(app, lambda: card(app).mood == Mood.ASKING, 15)
        assert "Send" in card(app).title and app.system.pc.message == "on my way" and app.system.pc.sent == []
        app._pressed(button)
        until(app, lambda: not app.busy, 15)
        assert app.system.pc.sent == sent


def test_what_they_asked_for_just_goes_out(start):
    script = [{"thought": "Write it", "plan": ["type", "send"], "do": {"action": "type", "id": 9, "text": "on my way", "clear": False, "enter": False}},
              do("click", id=10, kind="left"), do("done", summary="Finished."), {"finished": True, "missing": ""}]
    with FakeServer(script) as server:
        app, moods = start(Settings(brain="local", brain_url=server.url), "discord"), []
        ask_for(app, "tell them I'm on my way")
        until(app, lambda: moods.append(card(app).mood) or not app.busy, 15)
        assert app.system.pc.sent == ["on my way"] and Mood.ASKING not in moods


def test_a_dead_server_is_explained(start):
    app = start(Settings(brain="local", brain_url="http://127.0.0.1:9/v1"))
    ask_for(app, "anything")
    until(app, lambda: not app.busy, 15)
    assert card(app).mood == Mood.ERROR and card(app).buttons[0].label == "Fix it" and len(card(app).body) > 10
