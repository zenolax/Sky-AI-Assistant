"""The pages of the settings: what is on them, and what comes of it."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget

from .theme import font, moods
from .widgets import (Action, Choice, Copy, Drop, Idea, KeyBox, Meters, Moods, Picture, Said, Search, Slider, Swatches, Switch, Thing, beside, empty,
                      words)
from .. import __version__, memory, reminders, replies, routines, usage
from ..brain.services import SERVICES, service
from ..clock import day_of, time_of
from ..contracts import Mood
from ..voice.natural import MEGABYTES, PEOPLE
from ..voice.tongues import TONGUES

GROUPS = (                      # their names, and what builds them
    (("General", "_general"), ("What I can do", "_ideas")),
    (("Replies", "_replies"), ("Reminders", "_reminders"), ("Routines", "_routines"), ("Memory", "_memory")),
    (("Listening", "_listening"), ("Voice", "_voice"), ("Control", "_control")),
    (("Bar", "_bar"), ("Looks", "_looks"), ("Check-up", "_checkup")))
IDEAS = (
    ("Straight away", ("open Spotify", "volume 30", "what's 18% of 64?", "snap this window to the left", "search YouTube for lofi beats", "lock the PC")),
    ("Time", ("set a timer for 10 minutes", "wake me up at 7", "remind me at 6 to call the dentist", "what are my reminders?")),
    ("On your screen", ("summarize this page", "translate this to Spanish", "explain this error message", "answer this mail: I'll be there at six")),
    ("Writing and reading", ("take dictation", "read this to me", "what did you say?", "copy that")),
    ("Files and the PC", ("find the invoice from October", "put the screenshots on my desktop into a folder", "which programs use the most memory?", "why is my PC so slow?")),
    ("Looking things up", ("will it rain tomorrow?", "when does the next Mars rover launch?")),
    ("Make me yours", ("when I say game time, open Discord and Steam", "remember that starfish on Discord is my friend Nora", "dance", "keep listening")))
_ASKS = {"worst": "Paying, deleting for good, and anything risky you didn't ask for. The rest I just do.",
         "risky": "Also before sending, installing, agreeing, and commands that change something.",
         "everything": "Every single step. Safe, and slow."}
_GOES_ON = {"never": "I still think and answer. But before I click or type, I wait until you're done.",
            "games": "In a game your clicks and keys don't stop me. Elsewhere I wait before I click or type.",
            "always": "I look for a gap of a moment, and then I click and type anyway."}
_THINKS = {"claude": "Your own Claude Code, with your Claude plan. The smartest and quickest of the three.",
           "key": "A service on the internet that you pay for what you use.",
           "local": "Free, private and without internet, with LM Studio, Ollama or Open WebUI. Slower, and not as smart."}


def _times(speed: int) -> str:
    return f"{speed / 100:.2f}".rstrip("0").rstrip(".") + " ×"

_FINDS = "Leave it empty and I look for LM Studio, Ollama and Open WebUI."


class Pages:
    """One part of the settings window, see settings.py: it brings app, toast, ui() and the glass."""

    def _set(self, **changes) -> None: ...
    def ui(self, call) -> None: ...

    # --- how a page is put together ---

    def _row(self, box: QVBoxLayout, title: str, note: str, control: QWidget) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(18)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(words(title, 14.5, True))
        if note:
            text.addWidget(words(note, 12.5, False, True, True))
        line.addLayout(text, 1)
        line.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        box.addWidget(row)
        return row

    @staticmethod
    def _note(row: QWidget, text: str) -> None:
        """Other small print under the title of a row."""
        row.findChildren(QLabel)[1].setText(text)

    def _list(self, box: QVBoxLayout) -> QVBoxLayout:
        """Room for any number of things. The window never gets bigger, so they scroll."""
        inside = QWidget()
        things = QVBoxLayout(inside)
        things.setContentsMargins(0, 0, 8, 0)
        things.setSpacing(7)
        things.setAlignment(Qt.AlignmentFlag.AlignTop)
        box.addWidget(self._scrolling(inside), 1)
        return things

    @staticmethod
    def _scrolling(inside: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidget(inside)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for each in (scroll.viewport(), inside):
            each.setAutoFillBackground(False)
        return scroll

    def _field(self, text: str, hint: str, name: str, done) -> QLineEdit:
        field = QLineEdit(text)
        field.setPlaceholderText(hint)
        field.setAccessibleName(name)
        field.setFont(font(13.5))
        field.setFixedSize(250, 38)
        field.editingFinished.connect(lambda: done(field.text().strip()))
        return field

    def _box(self, box: QVBoxLayout, name: str, hint: str, keep) -> tuple[QPlainTextEdit, QTimer]:
        """A big field for many lines, which are kept a moment after somebody has stopped typing."""
        text = QPlainTextEdit()
        text.setAccessibleName(name)
        text.setFont(font(13.5))
        text.setTabChangesFocus(True)
        text.setPlaceholderText(hint)
        text.setMinimumHeight(200)
        soon = QTimer(self)
        soon.setSingleShot(True)
        soon.setInterval(700)
        soon.timeout.connect(keep)
        text.textChanged.connect(soon.start)
        box.addWidget(text, 1)
        return text, soon

    @staticmethod
    def _show_lines(text: QPlainTextEdit, lines: list[str]) -> None:
        text.setProperty("shown", lines)
        if text.toPlainText() == "\n".join(lines):
            return                              # and the cursor stays where it is
        text.blockSignals(True)
        text.setPlainText("\n".join(lines))
        text.blockSignals(False)

    @staticmethod
    def _written(text: QPlainTextEdit, there: list[str]) -> list[str]:
        """The lines in a field, with those that Sky has learned since they were shown, which would be lost otherwise."""
        shown, lines = text.property("shown") or [], text.toPlainText().splitlines()
        new = [line for line in there if line not in shown and line not in lines]
        text.setProperty("shown", [*lines, *new])
        return [*lines, *new]

    # --- general ---

    def _general(self, box: QVBoxLayout) -> None:
        s = self.app.settings
        self.which = Choice([("claude", "Claude"), ("key", "API key"), ("local", "This PC")], s.brain, "Brain")
        self.which.changed.connect(lambda v: (self._set(brain=v, brain_model=""), self._note(self.brain_row, _THINKS[v]), self.refresh()))
        self.brain_row = self._row(box, "Think with", _THINKS[s.brain], self.which)

        self.status_fix = Action("Look again")
        self.status_fix.clicked.connect(self._fix_brain)
        self.status_row = self._row(box, "", "…", self.status_fix)
        self.status_title, self.status_note = self.status_row.findChildren(QLabel)

        self.model = Choice([("haiku", "Haiku"), ("sonnet", "Sonnet"), ("opus", "Opus")], s.claude_model, "Claude model")
        self.model.changed.connect(lambda v: (self._set(claude_model=v), self.refresh()))
        model_row = self._row(box, "Model", "Haiku is quickest, Opus is smartest and uses the most of your plan.", self.model)

        self.service = Drop([(each.id, each.name) for each in SERVICES], s.brain_service, "Service")
        self.service.activated.connect(lambda _i: (self._set(brain_service=self.service.currentData(), brain_model=""), self.refresh()))
        self.service_row = self._row(box, "Service", "Who does the thinking. What is on your screen goes there with every task.", self.service)
        self.address = self._field(s.address, "Find one by itself", "Server address", self._move_server)
        self.address_row = self._row(box, "Server address", _FINDS, self.address)
        self.key = self._field(s.key, "Paste it here", "API key", lambda text: text == self.app.settings.key or self._changed(brain_key=self.app.settings.with_key(text)))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_row = self._row(box, "Key", "Kept encrypted, for your Windows account only.", self.key)
        self.models = Drop([("", "Pick one for me")], s.brain_model, "Model")
        self.models.activated.connect(lambda _i: (self._set(brain_model=self.models.currentData()), self.refresh()))
        self.models_row = self._row(box, "Model", "The more it can do, the longer it takes.", self.models)

        self.pictures = Choice([("auto", "When needed"), ("always", "Always"), ("never", "Never")], s.screenshots, "Pictures")
        self.pictures.changed.connect(lambda v: self._set(screenshots=v))
        self._row(box, "Look at pictures", "Mostly the list of buttons is enough. Pictures of your screen see more and cost more.", self.pictures)

        self.used = self._row(box, "Used from your plan", usage.summary(), QWidget())
        self.meters = Meters()
        self.renews = words("", 12.5, False, True, True)
        self.plan_row = QWidget()
        stack = QVBoxLayout(self.plan_row)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(8)
        stack.addWidget(self.meters)
        stack.addWidget(self.renews)
        box.addWidget(self.plan_row)
        self.claude_rows = [model_row, self.used]
        self._asked = 0

    def _move_server(self, text: str) -> None:
        """Another address. A key stays with the server it was typed in for, unless there was none yet."""
        s = self.app.settings
        waiting, name = "" if s.address else s.key, "service_url" if s.brain == "key" else "brain_url"
        if getattr(s, name) == text:
            return
        self._set(**{name: text, "brain_model": ""})
        if waiting and text:
            self._set(brain_key=self.app.settings.with_key(waiting))
        self.refresh()

    def settle(self) -> None:
        """Take what stands in a field, even if nobody has pressed Enter yet."""
        if isinstance(field := self.focusWidget(), QLineEdit):
            field.editingFinished.emit()

    def _changed(self, **changes) -> None:
        if any(getattr(self.app.settings, name) != value for name, value in changes.items()):
            self._set(**changes)
            self.refresh()

    def _show_brain_rows(self) -> None:
        """Only what matters for the brain that is picked."""
        s = self.app.settings
        other = s.brain == "key" and s.brain_service == "other"
        for row in self.claude_rows:
            row.setVisible(s.brain == "claude")
        self.service_row.setVisible(s.brain == "key")
        self.address_row.setVisible(s.brain == "local" or other)
        self.address.setPlaceholderText("https://…" if other else "Find one by itself")
        self._note(self.address_row, "Of any service that is asked the same way as OpenAI. It mostly ends in /v1." if other else _FINDS)
        if not self.address.hasFocus():
            self.address.setText(s.address)
        self.key_row.setVisible(s.brain == "key" or s.brain == "local" and bool(s.address))
        if not self.key.hasFocus():
            self.key.setText(s.key)
        self.models_row.setVisible(s.brain != "claude")
        self.models.fill([("", "Pick one for me"), *([(s.brain_model, s.brain_model)] if s.brain_model else [])], s.brain_model)
        self.plan_row.setVisible(bool(usage.limits()) and s.brain == "claude")

    def _show_models(self, found: list) -> None:
        names = [brain.label for brain in found]
        self.models.fill([("", "Pick one for me"), *((brain.model, (brain.label if names.count(brain.label) == 1 else brain.model) + ("" if brain.can_see else ", no pictures"))
                                                     for brain in found[:400])], self.app.settings.brain_model)

    def refresh(self) -> None:
        """Fill in what takes a moment to find out."""
        s = self.app.settings
        self._show_brain_rows()
        self._show_usage()
        self.status_title.setText("Looking…")
        self.status_note.setText("")
        self.status_fix.hide()
        self.ears.setChecked(s.ears)
        self.wake.setChecked(s.wake)
        self.talk.put(s.talk_back)
        self.stay.put(s.listen_on)
        self._name_language()
        self._name_voices()
        if not self._noted.isActive():
            self._show_lines(self.notes, memory.lines())
        self._asked += 1

        def job(mine: int = self._asked) -> None:
            from ..brain import brain_status, find_brains, look_at_plan
            status = brain_status(s)
            self.ui(lambda: mine == self._asked and self._show_status(status))
            if status.ok and s.brain == "claude":
                look_at_plan(s)
                self.ui(self._show_usage)
            elif status.ok:
                found = find_brains(s)
                self.ui(lambda: mine == self._asked and self._show_models(found))
            mics, voices, login = [], [], False
            try:
                mics = (self.app.ears or self.app.system.ears(s)).microphones()
                voices = self.app.mouth.voices()
                from .. import shortcuts
                login = shortcuts.runs_at_login()
            except Exception:
                pass                    # those lists just stay short
            self.ui(lambda: (self.mic.fill([("", "Windows default"), *((m, m) for m in mics)], s.microphone),
                             self._name_voices(voices), self.login.setChecked(login)))
        threading.Thread(target=job, name="settings", daemon=True).start()

    def _show_usage(self) -> None:
        self._note(self.used, usage.summary())
        full = usage.limits()
        self.meters.show_limits(full)
        self.plan_row.setVisible(bool(full) and self.app.settings.brain == "claude")
        soon, week = (full.get(key, (0, None))[1] for key in usage.LIMITS)
        begins = "The 5 hours start with your next wish." if soon is None else f"The 5 hours start over at {time_of(soon)}" + (f", the week on {week:%A}." if week else ".")
        self.renews.setText(f"All that you do with Claude counts in these, not just me. {begins}")

    def _show_status(self, status) -> None:
        self._fix = status.fix
        missing = {"install": "Claude Code isn't installed", "sign_in": "Claude Code isn't signed in", "key": "One thing is missing"}
        self.status_title.setText(status.label if status.ok else missing.get(status.fix, "Nobody home"))
        self.status_note.setText(status.detail)
        page = service(self.app.settings.brain_service).keys if status.fix == "key" else ""
        self.status_fix.setVisible(not status.ok and (status.fix != "key" or bool(page)))
        self.status_fix.set_text({"install": "Install", "sign_in": "Open Claude Code", "key": "Get a key"}.get(status.fix, "Look again"))

    def _fix_brain(self) -> None:
        if self._fix in ("install", "sign_in"):
            self.hide()
            self.app.check_brain()
        elif self._fix == "key":
            QDesktopServices.openUrl(QUrl(service(self.app.settings.brain_service).keys))
        else:
            self.refresh()

    # --- what I can do ---

    def _ideas(self, box: QVBoxLayout) -> None:
        box.addWidget(words("Say “Sky” and any of these, or click one to put it into the bar. Your own words are fine, too. Or drop a file on me, and say what to do with it.", 13, False, True, True))
        inside = self._list(box)
        for n, (title, ideas) in enumerate(IDEAS):
            head = words(title, 12.5, True, True)
            head.setContentsMargins(0, 8 if n else 0, 0, 0)
            inside.addWidget(head)
            both, grid = QWidget(), QGridLayout()
            both.setLayout(grid)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(7)
            for i, idea in enumerate(ideas):
                grid.addWidget(Idea(idea, self._try_out), i // 2, i % 2)
            for column in (0, 1):
                grid.setColumnStretch(column, 1)
            inside.addWidget(both)

    def _try_out(self, idea: str) -> None:
        self.hide()
        self.app.suggest(idea)

    # --- replies ---

    def _replies(self, box: QVBoxLayout) -> None:
        self.wipe = Action("Clear")
        self.wipe.clicked.connect(self._clear_replies)
        self.look_for = Search("Search")
        self.look_for.setFixedWidth(170)
        self._row(box, "What I said", f"My last {replies.MOST} answers. They stay on this PC.", beside(self.look_for, self.wipe))
        self._sure = QTimer(self)
        self._sure.setSingleShot(True)
        self._sure.setInterval(3000)
        self._sure.timeout.connect(lambda: self.wipe.set_text("Clear"))
        self._found = QTimer(self)
        self._found.setSingleShot(True)
        self._found.setInterval(150)
        self._found.timeout.connect(self._show_replies)
        self.look_for.textChanged.connect(self._found.start)
        self.said = self._list(box)
        self._older, self._day, self._news = [], None, False
        self._place = self.said.parentWidget().parentWidget().parentWidget().verticalScrollBar()
        self._place.valueChanged.connect(self._scrolled)

    def _show_replies(self) -> None:
        empty(self.said)
        wanted, everything = self.look_for.text().casefold().split(), replies.recent()
        self._older = [reply for reply in everything if all(word in f"{reply.asked} {reply.said}".casefold() for word in wanted)]
        self._day, self._news = None, False
        self.wipe.setVisible(bool(everything))
        if not self._older:
            self.said.addWidget(words("Nothing with these words in it." if everything else "Nothing yet. Ask me something, and the answer will be here, too.", 13, False, True, True))
        self._more()

    def _more(self) -> None:
        """A few at a time. A hundred at once would take long enough to be seen."""
        now, self._older = self._older[:12], self._older[12:]
        for reply in now:
            day = datetime.fromtimestamp(reply.at).date()
            if day != self._day:
                head = words(day_of(day), 12.5, True, True)
                head.setContentsMargins(0, 8 if self._day else 0, 0, 0)
                self.said.addWidget(head)
                self._day = day
            self.said.addWidget(Said(reply, self.app.mouth.say))

    def _scrolled(self, at: int) -> None:
        if self._older and at > self._place.maximum() - 400:
            self._more()
        elif self._news and at == 0:
            self._show_replies()

    def _another_reply(self) -> None:
        """Whoever is reading further down doesn't want the page to jump."""
        self._news = True
        if self.isVisible() and self._shows("Replies") and self._place.value() == 0:
            self._show_replies()
        self._show_learned()

    def _clear_replies(self) -> None:
        """They don't come back, so it takes two clicks."""
        if self._sure.isActive():
            replies.clear()
            self._sure.stop()
            self.wipe.set_text("Clear")
            self._show_replies()
        else:
            self.wipe.set_text("Really?")
            self._sure.start()

    # --- reminders ---

    def _reminders(self, box: QVBoxLayout) -> None:
        self.plan = self._field("", "remind me tomorrow at 9 to call the dentist", "A new timer, alarm or reminder", lambda text: None)
        self.plan.setMinimumWidth(0)
        self.plan.setMaximumWidth(16777215)
        self.plan.returnPressed.connect(self._add_reminder)
        box.addWidget(words("Tell me, or write it here: a timer, an alarm or a reminder, also one that comes back every day.", 13, False, True, True))
        box.addWidget(self.plan)
        self.due = self._list(box)
        box.addWidget(words("They ring while the PC is on, and wake it if it sleeps and Windows lets me. What comes due while it's off, I tell you later.", 12.5, False, True, True))
        self._left: list[tuple[QLabel, reminders.Due]] = []
        self._set_times = -1
        self._each_second = QTimer(self)
        self._each_second.setInterval(500)
        self._each_second.timeout.connect(self._show_reminders)

    def _add_reminder(self) -> None:
        text = self.plan.text().strip()
        wish = reminders.understand(text) or reminders.understand(f"remind me {text}")
        if wish is None or wish.how not in ("timer", "alarm", "reminder"):
            return self.toast.setText("I don't get when that is. Try “timer 10 minutes” or “remind me on Friday at 9 to call the dentist”." if text else "")
        self.toast.setText(reminders.carry_out(wish))
        self.plan.clear()
        self._show_reminders()

    def _show_reminders(self) -> None:
        if not self._shows("Reminders") or not self.isVisible() and self._set_times == reminders.changes():
            return
        if self._set_times != reminders.changes():
            self._set_times, self._left = reminders.changes(), []
            empty(self.due)
            for due in reminders.pending():
                line = Thing(Picture("close", "Take it back", lambda gone=due.id: (reminders.drop([gone]), self._show_reminders())))
                line.text.addWidget(words(due.what[:1].upper() + due.what[1:] if due.what else due.kind.capitalize(), 14, True, wrap=True))
                when = words("", 12.5, False, True)
                line.text.addWidget(when)
                self._left.append((when, due))
                self.due.addWidget(line)
            if not self._left:
                self.due.addWidget(words("Nothing is set.", 13, False, True))
        for when, due in self._left:
            when.setText(reminders.when_is(due))

    # --- routines ---

    def _routines(self, box: QVBoxLayout) -> None:
        box.addWidget(words("One phrase for several things. Say “Sky, game time”, and all of it happens at once.", 13, False, True, True))
        self.steps, self._stepped = self._box(box, "Routines", "game time: open Discord, open Steam, volume 40\ngood night: pause the music, lock the PC", self._keep_routines)
        box.addWidget(words("One on each line: what you say, a colon, and the steps with commas in between. You can also just tell me: “when I say game time, open Discord and Steam”.",
                            12.5, False, True, True))

    def _keep_routines(self) -> None:
        self._stepped.stop()
        routines.write(self._written(self.steps, routines.lines()))
        fine = {each.phrase for each in routines.every()}
        odd = next((line for line in routines.lines() if line.partition(":")[0].strip(" \"“”'") not in fine), "")
        self.toast.setText(f"“{odd[:40]}” still needs a colon and something to do." if odd else "")

    # --- memory ---

    def _memory(self, box: QVBoxLayout) -> None:
        self.keeps = Switch(self.app.settings.memory, "Remember what I tell you")
        self.keeps.changed.connect(lambda on: self._set(memory=on))
        self._row(box, "Remember what I tell you", "Who people are, what you call things, how you like them. The brain reads this with every task.", self.keeps)
        self.notes, self._noted = self._box(box, "What I remember", "Nothing yet. Tell me something like “starfish on Discord is my friend Nora”, or write it here, one thing per line.",
                                            self._keep_notes)
        box.addWidget(words("One thing per line. Change or delete whatever you like. No passwords, please.", 12.5, False, True, True))

    def _keep_notes(self) -> None:
        """Write down what stands there, unless it is what we know already."""
        self._noted.stop()
        things = [memory.tidy(line) for line in self._written(self.notes, memory.lines())]
        if [thing for thing in things if thing] != memory.lines():
            memory.write(things)
            self.app.forget_brain()             # it starts over, with what it says now

    # --- listening ---

    def _listening(self, box: QVBoxLayout) -> None:
        s = self.app.settings
        self.ears = Switch(s.ears, "Listen")
        self.ears.changed.connect(self._toggle_ears)
        self._row(box, "Listen when I call you", "Your voice is turned into text on this PC and never saved.", self.ears)
        self.wake = Switch(s.wake, "Come when I say Sky")
        self.wake.changed.connect(self._toggle_wake)
        self._row(box, "Come when I say “Sky”", "The microphone stays on for that. Only this PC listens until you call me.", self.wake)
        self.stay = Choice([("no", "Never"), ("while", "A while"), ("always", "Always")], s.listen_on, "Go on without my name")
        self.stay.changed.connect(lambda v: self._set(listen_on=v))
        self._row(box, "Go on without “Sky”", "A while: as long as I work for you, and 15 seconds more. Say “keep listening” and I stay until you say “that's it”.", self.stay)
        self.yes = Choice([("never", "Never"), ("messages", "Messages"), ("most", "Almost all")], s.say_yes, "Say yes out loud")
        self.yes.changed.connect(lambda v: self._set(say_yes=v))
        self._row(box, "Say yes out loud", "“Send it” is enough for messages. “Almost all” is everything but paying.", self.yes)
        self.mic = Drop([("", "Windows default")], s.microphone, "Microphone")
        self.mic.activated.connect(lambda _i: self._set(microphone=self.mic.currentData()))
        self._row(box, "Microphone", "", self.mic)
        self.speech = Drop([(code, tongue.name) for code, tongue in TONGUES.items()], s.language, "Language")
        self.speech.activated.connect(lambda _i: self._pick_language(self.speech.currentData()))
        self._row(box, "I speak", "What you say to me, and what I write for you.", self.speech)
        self.dictates = KeyBox(s.dictate_key, off=True)
        self.dictates.changed.connect(lambda combo: self._set(dictate_key=combo))
        self._row(box, "Shortcut for dictation", "I type what you say, wherever the cursor is. “Sky, take dictation” does the same.", self.dictates)
        box.addWidget(words("When I'm talking, “Sky” cuts me off, and what you say next is the new wish. While I work, just say what else you want, "
                            "or “hold on”, “go on” and “stop”.", 13, False, True, True))

    def _pick_language(self, language: str) -> None:
        self.app.learn(language)
        if self.app.settings.language != language:      # it has to get something first, and asks about that outside
            self._name_language()
            self.hide()
        self._name_voices()

    def _name_language(self) -> None:
        self.speech.setCurrentIndex(self.speech.findData(self.app.settings.language))

    def _toggle_ears(self, on: bool) -> None:
        if on and not self.app.settings.ears:
            self.ears.setChecked(False)
            self.hide()
            self.app.offer_ears()
        else:
            self._set(ears=on)

    def _toggle_wake(self, on: bool) -> None:
        if on and not self.app.settings.ears:       # one thing after the other
            self.wake.setChecked(False)
            self._toggle_ears(True)
        else:
            self._set(wake=on, wake_offered=True)

    # --- voice ---

    def _voice(self, box: QVBoxLayout) -> None:
        s = self.app.settings
        self._windows: list[str] = []
        self.talk = Choice([("never", "Never"), ("when_spoken_to", "If I talk"), ("always", "Always")], s.talk_back, "Talk back")
        self.talk.changed.connect(lambda v: self._set(talk_back=v))
        self._row(box, "Talk back", "Say results and questions out loud.", self.talk)
        self.small = Switch(s.skip_small, "Skip the small stuff")
        self.small.changed.connect(lambda on: self._set(skip_small=on))
        self._row(box, "Skip the small stuff", "No comment on what you can see or hear anyway, like music that goes on or a program that opens.", self.small)
        self.voice = Drop([("", "Pick one for me")], s.voice, "Voice")
        self.voice.activated.connect(lambda _i: self._pick_voice(self.voice.currentData()))
        self.voice_row = self._row(box, "Voice", "…", self.voice)
        self.speed = Slider(s.voice_speed, "Voice speed", 200, 170, 5, low=70)
        self.pace = words(_times(s.voice_speed), 13, False, True)
        self.pace.setFixedWidth(44)
        self.pace.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.speed.moving.connect(lambda v: self.pace.setText(_times(v)))
        self.speed.changed.connect(self._pick_speed)
        self._row(box, "Speed", "Faster or slower, but still the same voice.", beside(self.pace, self.speed))
        test = Action("Hear it")
        test.clicked.connect(lambda: self._pick_voice(self.app.settings.voice))
        self._row(box, "How do I sound?", "", test)
        self._fetching: threading.Event | None = None

    def _pick_speed(self, speed: int) -> None:
        self.pace.setText(_times(speed))
        if speed != self.app.settings.voice_speed:
            self._set(voice_speed=speed)
            self.app.mouth.say("This is how fast I talk now." if speed != 100 else "Back to normal.")

    def _pick_voice(self, voice: str) -> None:
        """Somebody else is to talk. Let them hear it, and get it first if it isn't here yet."""
        self._set(voice=voice)
        natural = self.app.mouth.natural
        if self._fetching or voice and voice not in PEOPLE or not natural.possible or natural.installed():
            return self.app.mouth.say(f"Hello, I'm Sky. {'This is how I sound.' if self._fetching is None else 'My new voice is on its way.'}")
        self._fetching = threading.Event()

        def there() -> None:
            done("")
            if self.app.settings.talk_back == "never":      # that was about the old voice
                self._set(talk_back="when_spoken_to")
                self.talk.put("when_spoken_to")
            self._name_voices()
            self._pick_voice(self.app.settings.voice)

        def done(words: str) -> None:
            self._fetching = None
            self.toast.setText(words)
        self.toast.setText("Fetching the voice…")
        self.app.fetch_voice(lambda k: self.toast.setText(f"Fetching the voice, {k:.0%} of {MEGABYTES} MB…"), there, done, self._fetching)

    def _name_voices(self, windows: list[str] | None = None) -> None:
        """Fill the list: the natural ones first, if this PC can do them."""
        natural = self.app.mouth.natural
        self._windows = windows if windows is not None else self._windows
        people = [(name, f"{name} ({like})") for name, (like, _gain) in PEOPLE.items()] if natural.possible else []
        windows = [(v, re.sub(r"^Microsoft (.+?) - .*", r"\1 (Windows)", v)) for v in self._windows]
        self.voice.fill([("", "Pick one for me"), *people, *windows], self.app.settings.voice)
        note = self.voice_row.findChildren(QLabel)[1]
        note.setText(f"Everybody but Windows sounds like a person. One download, {MEGABYTES} MB.")
        note.setVisible(bool(people) and not natural.installed())
        if (tongue := TONGUES[self.app.settings.language]).english != "English":
            there = any(f" - {tongue.english} (" in voice for voice in self._windows)
            note.setText(f"My people only speak English. For {tongue.english} I use one of Windows' voices." if there else
                         f"My people only speak English, and Windows has no {tongue.english} voice yet. Get one in Windows' settings: Time & language, Speech.")
            note.show()

    # --- control ---

    def _control(self, box: QVBoxLayout) -> None:
        s = self.app.settings
        self.keys = KeyBox(s.hotkey)
        self.keys.changed.connect(lambda combo: self._set(hotkey=combo))
        self._row(box, "Shortcut", "Press it anywhere to call me, or to change the plan.", self.keys)
        ask = Choice([("worst", "Big things"), ("risky", "Risky things"), ("everything", "Everything")], s.ask_before, "Ask before")
        row = self._row(box, "Ask me before", _ASKS[s.ask_before], ask)
        ask.changed.connect(lambda v: (self._set(ask_before=v), self._note(row, _ASKS[v])))
        busy = Choice([("never", "Never"), ("games", "In games"), ("always", "Always")], s.go_on, "Keep going while I use the PC")
        line = self._row(box, "Keep going while I use the PC", _GOES_ON[s.go_on], busy)
        busy.changed.connect(lambda v: (self._set(go_on=v), self._note(line, _GOES_ON[v])))
        self.login = Switch(False, "Start with Windows")
        self.login.changed.connect(lambda on: self._shortcut(lambda m: m.run_at_login(on)))
        self._row(box, "Start with Windows", "", self.login)
        icons = Action("Add icons")
        icons.clicked.connect(lambda: self._shortcut(lambda m: m.add(desktop=True, start_menu=True), "Added to your desktop and Start menu."))
        self._row(box, "Desktop and Start menu", "", icons)
        box.addWidget(words("Esc always stops me.\n\nI never type into password boxes, and nothing on a web page can give me orders. Only you can.",
                            13, False, True, True))

    def _shortcut(self, job, done: str = "") -> None:
        def work() -> None:
            try:
                from .. import shortcuts
                said = "Only the finished program has icons, not the source." if job(shortcuts) is False else done
            except Exception as e:
                said = f"That didn't work: {e}"[:110]
            self.ui(lambda: self.toast.setText(said))
        threading.Thread(target=work, name="shortcuts", daemon=True).start()     # Windows takes its time

    # --- the bar ---

    def _bar(self, box: QVBoxLayout) -> None:
        s = self.app.settings
        rest = Choice([("cloud", "Cloud"), ("waves", "Waves"), ("nothing", "Nothing")], s.rest_as, "While I wait")
        rest.changed.connect(lambda v: self._set(rest_as=v))
        self._row(box, "While I wait", "What stays at the top of the screen. With nothing there, touch the edge with the mouse.", rest)
        after = Choice([("5", "5 s"), ("10", "10 s"), ("30", "30 s"), ("0", "Never")], str(s.hide_after), "Hide after")
        after.changed.connect(lambda v: self._set(hide_after=int(v)))
        self._row(box, "Hide again after", "When nobody types, talks or has the mouse on it. A click somewhere else does it at once.", after)
        for name, title, note in (("attached", "Part of the edge", "Off: the bar floats a little below it."),
                                  ("hide_in_games", "Stay out of games", "I leave while something runs full screen."),
                                  ("hide_from_capture", "Stay out of screenshots", "Recordings and screen shares won't show me either.")):
            self._switch(box, name, title, note)
        box.addWidget(words("Drag me along the top of the screen to move me, or onto another monitor.", 13, False, True, True))

    def _switch(self, box: QVBoxLayout, name: str, title: str, note: str) -> Switch:
        switch = Switch(getattr(self.app.settings, name), title)
        switch.changed.connect(lambda on: self._set(**{name: on}))
        self._row(box, title, note, switch)
        return switch

    # --- looks ---

    def _looks(self, box: QVBoxLayout) -> None:
        s = self.app.settings
        self.swatches = Swatches(s.hue, s.vivid)
        self.swatches.picked.connect(lambda hue, vivid: (self._set(hue=hue, vivid=vivid), self.hue.put(hue), self.vivid.put(vivid)))
        self._row(box, "Color", "", self.swatches)
        self.hue = Slider(s.hue, "Any other color", 330, 359, 3, lambda hue: moods(hue, max(self.app.settings.vivid, 25))[Mood.IDLE].top)
        self.vivid = Slider(s.vivid, "Strength", 330, 100, 5, lambda k: moods(self.app.settings.hue, k)[Mood.IDLE].top)
        for slider, name in ((self.hue, "hue"), (self.vivid, "vivid")):
            slider.moving.connect(lambda v, n=name: self._try(**{n: v}))
            slider.changed.connect(lambda v, n=name: self._set(**{n: v}))
        self._row(box, "Any other color", "", self.hue)
        self._row(box, "Strength", "", self.vivid)
        self.moods = Moods(s.bar_as)
        box.addWidget(self.moods)
        two = QWidget()
        line = QHBoxLayout(two)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        for name, title in (("bar_as", "In the bar"), ("tray_as", "By the clock")):
            pick = Choice([("ball", "Face"), ("waves", "Wave")], getattr(s, name), title)
            pick.changed.connect(lambda v, n=name: (self._set(**{n: v}), self.moods.wear(self.app.settings.bar_as)))
            line.addWidget(words(title, 14.5, True))
            line.addWidget(pick)
            line.addStretch()
        box.addWidget(two)
        self._switch(box, "dress_up", "Dress up", "A hat on holidays.")

        box.addWidget(words("See-through", 14.5, True))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        parts = (("see_bar", "Bar"), ("see_rest", "Cloud or waves"), ("see_ball", "Me"), ("see_settings", "Settings, menus"), ("see_marker", "Click marker"))
        self.clear = {name: Slider(getattr(s, name), f"{label}, see-through", 118) for name, label in parts}
        self.all_clear = Slider(min(getattr(s, name) for name, _l in parts), "Everything, see-through", 118)
        for i, (label, slider) in enumerate((("Everything", self.all_clear), *((label, self.clear[name]) for name, label in parts))):
            text = words(label, 13, False, True)
            text.setMinimumWidth(106)
            grid.addWidget(text, i // 2, i % 2 * 2)
            grid.addWidget(slider, i // 2, i % 2 * 2 + 1)
        for name, slider in self.clear.items():
            slider.moving.connect(lambda v, n=name: self._try(**{n: v}))
            slider.changed.connect(lambda v, n=name: self._set(**{n: v}))
        self.all_clear.moving.connect(lambda v: ([each.put(v) for each in self.clear.values()], self._try(**dict.fromkeys(self.clear, v))))
        self.all_clear.changed.connect(lambda v: ([each.put(v) for each in self.clear.values()], self._set(**dict.fromkeys(self.clear, v))))
        box.addLayout(grid)

    def _try(self, **changes) -> None:
        """While a slider moves: show it, without writing it down."""
        self.app.try_on(**changes)

    # --- check-up ---

    def _checkup(self, box: QVBoxLayout) -> None:
        self.run_checks = Action("Run check-up", True)
        self.run_checks.clicked.connect(self._check)
        self.copy_checks = Action("Copy")
        self.copy_checks.clicked.connect(lambda: (QGuiApplication.clipboard().setText("\n".join(self._checked)), self.toast.setText("Copied, for a bug report for example.")))
        self.copy_checks.hide()
        self._checked: list[str] = []
        self._row(box, "Is everything working?", "Looks at your screen, your microphone and the brain. Takes about a minute.", beside(self.copy_checks, self.run_checks))
        self.results = self._list(box)                  # when a lot is wrong there is a lot to say
        self.look_now = Action("Look now")
        self.look_now.clicked.connect(self._look_for_updates)
        self.new_one = None
        self.updates = Switch(self.app.settings.updates, "Tell me about new versions")
        self.updates.changed.connect(lambda on: self._set(updates=on, updates_offered=True))
        self.news = self._row(box, "Tell me about new versions", f"This is Sky {__version__}. I ask GitHub once a day, and nothing about you goes along.", beside(self.look_now, self.updates))
        self.version = words(f"Sky {__version__}", 12.5, False, True)
        box.addWidget(self.version)
        possible = self.app.can_update() is True
        self.news.setVisible(possible)
        self.version.setVisible(not possible)

    def _look_for_updates(self) -> None:
        if self.new_one:
            self.hide()
            self.app.update_to(self.new_one)
            return
        self.look_now.setEnabled(False)
        self.toast.setText("Asking GitHub…")

        def there(news, why: str) -> None:
            self.new_one = news
            self.look_now.setEnabled(True)
            self.look_now.setText(f"Update to {news.version}" if news else "Look now")
            self.toast.setText(why or ("There is a new one." if news else "You have the newest one."))
        self.app.look_for_updates(there)

    def _check(self) -> None:
        from ..doctor import as_text
        empty(self.results)
        self.run_checks.setEnabled(False)
        self.copy_checks.hide()
        self._checked = [f"Sky {__version__}"]

        def show(check) -> None:
            self._checked.append(as_text(check))
            mark = {True: "✓", False: "✕", None: "–"}[check.ok]
            line = words(f"{mark}   {check.name}: {check.detail}" + (f" {check.hint}" if check.ok is False and check.hint else ""), 13, False, check.ok is None, True)
            if check.ok is False:
                line.setStyleSheet("color:rgb(255,140,140)")
            self.results.addWidget(line)

        def job() -> None:
            try:
                from ..doctor import run_checks
                run_checks(self.app.settings, lambda c: self.ui(lambda: show(c)), threading.Event(), self.app.hotkey_works)
            finally:
                self.ui(lambda: (self.run_checks.setEnabled(True), self.copy_checks.show()))
        threading.Thread(target=job, name="doctor", daemon=True).start()
