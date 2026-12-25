"""Ties everything together: the hotkey, the ball, the voice, the brain and the hands.

Everything here runs on the Qt thread, except the methods under "called on the agent's thread".
Other threads come back through ui().
"""
from __future__ import annotations

import logging
import math
import queue
import random
import sys
import threading
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QApplication

from . import __version__, clock, dictation, reminders, replies, routines, updates, usage
from .brain import Agent, Nobody, brain_status, open_brain
from .config import HOME, Settings
from .contracts import Approval, BrainError, DesktopError, Interrupted, Mood, Outcome, Rect, Stopped
from .control import Control
from .face import hats, theme, winlook
from .face.aim import Aim
from .face.pill import Button, Card, Pill, pages
from .face.glass import Backdrop
from .face.screens import home_screen, to_logical, to_physical
from .hands.files import handed
from .voice import address
from .voice.natural import MEGABYTES, PEOPLE, SOMEBODY
from .voice.tongues import TONGUES

log = logging.getLogger("sky.app")
IDLE_MINUTES = 10
HELLO = "Hello, Sky here. Much better, isn't it?"
ATTENTIVE = 30.0            # seconds after a question in which an answer is for us, even without our name in it
AFTER = 15.0                # seconds after a wish in which the next one needs no name either
ALONE = 20                  # minutes without a word after which it stops listening to everything
SONG_OVER, AT_LEAST = 4, 45                 # seconds of silence after which it leaves the stage, and how long it dances without any music
AWAY = 45                                   # seconds without a hand on anything: nobody is there
ALOUD = 40_000                              # characters to read out at most, which is an hour
FRESH = 900                                 # seconds for which "copy that" means our last answer
RINGS, WAKES, LATE = 60, 300, 120           # seconds a bell goes on, an alarm, and after which it was missed and there is no use in ringing
SEEN = 0.6                                  # seconds the last page of a question has to be there before a click on yes counts
RISKY = {"pay", "delete", "install", "run", "allow", "system"}      # a yes out loud is only enough for these if the user wants that


class App(QObject):
    dressed = Signal()          # the colours have changed
    replied = Signal()          # there is another answer to look up
    _call = Signal(object)
    _level = Signal(float)
    _murmur = Signal(float)
    _voice = Signal(float)

    def __init__(self, settings: Settings, system=None) -> None:
        super().__init__()
        self.settings = settings
        self.system = system or RealSystem()
        self.control = Control()
        self._call.connect(lambda f: f(), Qt.ConnectionType.QueuedConnection)

        theme.dress(settings.hue, settings.vivid)
        self.backdrop = Backdrop() if sys.platform == "win32" else None
        self.pill = Pill(self.backdrop)
        if self.backdrop:
            self.backdrop.changed.connect(self.pill.glass_changed)
        self.aim = Aim()
        self.hidden = False                 # kept out of screenshots?
        self._apply_window_tricks()
        self.pill.submitted.connect(self._submitted)
        self.pill.pressed.connect(self._pressed)
        self.pill.opened.connect(self._clicked)
        self.pill.dismissed.connect(self._escaped)
        self.pill.typed.connect(self._typing)
        self.pill.moved.connect(self._moved)
        self.pill.away.connect(self._clicked_away)
        self.pill.poked.connect(self._bow)
        self.pill.offered.connect(self._offered)
        self.pill.dropped.connect(self._dropped)
        self.pill.recalled.connect(self._recall)
        self.pill.menu.connect(lambda spot, on_field: self.show_menu(spot, on_field))
        self.show_menu = lambda spot, on_field: None        # the tray icon knows better
        self._wear()
        self._level.connect(self.pill.set_level)
        self._level.connect(self._touch)
        self._murmur.connect(self.pill.murmur)

        self.desktop = self.system.desktop(self.control, settings, self._cover)
        self.control.on_taken = lambda: self.ui(self._step_aside)
        self.watcher = self.system.watcher(lambda which="": self.ui(self._dictate_here if which else self.summon), lambda kind: self.ui(self._on_user, kind), self.desktop)
        self.mouth = self.system.mouth(settings.voice)
        self.mouth.on_level, self.mouth.speed, self.mouth.language = self._voice.emit, settings.voice_speed, settings.language
        self._voice.connect(self.pill.talk)
        self.ears = None
        self.wake = None                    # waits for our name, if the user wants that
        self.staying = settings.listen_on == "always"       # listens to everything, name or not, until somebody says that's it
        self._cut_off = False               # somebody called while we were talking
        self._waiting = Card()              # what the pill shows while it only waits
        self.brain = None
        self.agent: Agent | None = None

        self.busy = False                   # a task is running, paused or waiting for an answer
        self._asking = False                # waiting for a yes or no
        self._question = Approval("", "", "", "step")       # to this, one page at a time
        self._pages, self._page, self._turned = [""], 0, 0.0
        self._attentive = 0.0               # until then nobody has to say our name to answer
        self._name_due = False              # this answer began after that
        self._purpose = ""                  # what the text field is for: "task", "steer", "answer", or "" when closed
        self._hold = False                  # the user clicked or typed: wait for "Keep going"
        self._spoken = False                # the task was spoken, so speak back
        self._by_name = False               # we were called by name, so nobody has touched anything
        self._steps = 0
        self._home_window = None            # what was in front before we were called
        self._answers: queue.Queue = queue.Queue()
        self._listening: threading.Event | None = None
        self._warming: threading.Event | None = None
        self._actions: dict[str, object] = {}
        self._last_card = Card()
        self._tucked = False                # a question is open, but was clicked away, so only a reminder is there
        self._closing = self.rest           # what the x does to a message
        self._draft = ("", 0.0)             # words that were typed and not sent, and when
        self._touched = 0.0                 # when somebody last typed or talked
        self._left = 0.0                    # when somebody last clicked somewhere else
        self._asked = ""                    # the question of the agent that is open
        self.music = None                   # what it dances to, while it does
        self._danced, self._on_top = 0.0, False         # since when, and whether that was over a game
        self._played = False                # whether there was any music to dance to
        self._unseen = 0                    # for how many rounds we have been hidden
        self.hat = ""                       # what we wear today
        self._given: list[str] | str = ""   # what somebody has dropped on us
        self._before: tuple[int, list[str]] | None = None   # where they are among their earlier wishes
        self._declined = ""                 # the version they have heard about
        self._unheard, self._missed = 0.0, 0            # since when an answer waits for a sign that somebody saw it, and how many nobody did
        self._due: list[tuple[reminders.Due, bool]] = []        # what has come due and nobody has seen yet, and whether that's too late
        self._rings = False                 # the first of them is on this card
        self._bell, self._ring_until, self._sounds = Card(), 0.0, False
        self._set_times, self._pending = -1, []         # what is set, as of that change
        self._since = 0.0                   # since when the card says what it says
        self.dictation: dictation.Dictation | None = None       # types what somebody says, while it does
        self._then = None                   # what comes after it

        self._jobs: queue.Queue = queue.Queue()
        self._worker = threading.Thread(target=self._work, name="agent", daemon=True)
        self._worker.start()

        self._still = self._timer(900, self._mouse_is_still)
        self._fade = self._timer(0, self._fade_out)
        self._ponder = self._timer(2600, self._still_thinking)
        self._unused = self._timer(10_000, self._put_away)
        self._rest = self._timer(IDLE_MINUTES * 60_000, self._go_to_sleep)
        self._enough = self._timer(0, lambda: self.pill.attend(False))
        self._alone = self._timer(ALONE * 60_000, lambda: self.stay(False))
        self._look_again = self._timer(100_000, self._look_at_plan)
        self._quiet = self._timer(RINGS * 1000, lambda: self._sound(False))
        self._ticks = QTimer(self)
        self._ticks.timeout.connect(self._look_at_the_clock)
        self._ticks.start(500)
        self._rounds = QTimer(self)
        self._rounds.timeout.connect(self._make_rounds)
        self._rounds.start(1500)

        for screen in QGuiApplication.screens():
            screen.geometryChanged.connect(self._settle)
        app = QGuiApplication.instance()
        app.screenAdded.connect(lambda s: (s.geometryChanged.connect(self._settle), self._settle()))
        app.screenRemoved.connect(lambda _s: self._settle())
        app.primaryScreenChanged.connect(lambda _s: self._settle())

    def _timer(self, ms: int, call) -> QTimer:
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(ms)
        t.timeout.connect(call)
        return t

    def ui(self, call, *args) -> None:
        """Run something on the Qt thread, from any thread."""
        self._call.emit(lambda: call(*args))

    def start(self, first_run: bool) -> None:
        self._settle()
        self.pill.show()
        self._jobs.put(self.desktop.warm_up)
        self.watcher.start()
        if self.can_update():
            threading.Thread(target=updates.clean_up, args=(updates.folder(),), name="tidying up", daemon=True).start()
        self.hotkey_works = self.watcher.set_hotkey(self.settings.hotkey)
        if self.settings.dictate_key and not self.watcher.set_hotkey(self.settings.dictate_key, "dictate"):
            log.warning("another program has the shortcut for dictation")
        if not self.hotkey_works:
            self.tell(Mood.ERROR, f"Another program already uses {nice(self.settings.hotkey)}",
                      "Pick a different shortcut", ("Settings", self.open_settings), ("Later", self.rest))
        elif first_run:
            self.settings.seen_version = __version__
            self.settings.language = self.mouth.language = self.system.language()
            self.settings.save()
            QTimer.singleShot(900, self.welcome)
        else:
            QTimer.singleShot(1500, lambda: (self._say_hello(), self._offer()))
        self._tune_in()

    # --- looks ---

    def _wear(self) -> None:
        s = self.settings
        self.pill.wear(s.rest_as, s.attached, s.see_bar / 100, s.see_rest / 100, s.see_ball / 100, s.bar_as)
        self.aim.see = s.see_marker / 100

    def _apply_window_tricks(self) -> None:
        s = self.settings.hide_from_capture
        self.hidden = winlook.hide_from_capture(self.pill, s) and s
        winlook.hide_from_capture(self.aim, s)
        winlook.never_activate(self.pill, True)
        self.pill.seen = not self.hidden

    def _settle(self, *_args) -> None:
        self.pill.place(home_screen(self.settings.orb_screen).geometry(), self.settings.orb_x)

    def _moved(self, screen: str, where: float) -> None:
        self.settings.orb_screen, self.settings.orb_x = screen, where
        self.settings.save()

    def _cover(self) -> list[Rect]:
        """Where we are on screen, for painting over when Windows can't leave us out of pictures."""
        if self.hidden or not self.pill.isVisible():
            return []
        spot = self.pill.capsule() if self.pill.card != Card() else self.pill.tray()
        return [to_physical(spot.translated(self.pill.pos()), self.pill.screen())]

    def _show(self, card: Card, fade: float = 0) -> None:
        self._fade.stop()
        self._ponder.stop()
        self._since = time.monotonic()
        self.pill.show()
        self.pill.show_card(card)
        if fade:
            self._fade.start(round(fade * 1000))

    def _fade_out(self) -> None:
        if self._mouse_on_pill() or self.mouth.speaking and not self.music:
            self._fade.start(1200)
        elif not self.busy and not self._purpose:
            self.rest()

    def rest(self) -> None:
        """Back behind the cloud."""
        self._purpose = ""
        self._unused.stop()
        self._stop_listening()
        self.pill.field.clear()
        self._show(Card())
        winlook.never_activate(self.pill, True)

    def _when_free(self, call) -> None:
        """For what can wait until nobody needs the bar for anything else."""
        if self.busy or self._purpose or self._asking or self.dictation or self._rings:
            QTimer.singleShot(500, lambda: self._when_free(call))
        else:
            call()

    def _progress(self, title: str, done: float, size: str, cancel: threading.Event) -> None:
        """How far a download has come, unless the bar shows something else by now. It comes back after that."""
        if not cancel.is_set() and not (self.busy or self._purpose or self._asking or self.dictation or self._rings) and (not done or self.pill.card == Card() or self.pill.card.mood == Mood.LOADING):
            self.tell(Mood.LOADING, title, f"{done:.0%} of {size}", ("Cancel", lambda: (cancel.set(), self.rest())), progress=done)

    def tell(self, mood: Mood, title: str, note: str = "", *buttons, body: str = "", progress: float | None = None, fade: float = 0,
             hint: str = "", copy: str = "", closing=None) -> None:
        """Show a message with buttons, each a (label, what it does) pair. The first is the main one. copy is a text that a
        small button puts on the clipboard, closing is what the x does."""
        self._actions = {str(i): action for i, (_label, action) in enumerate(buttons)} | {"copy": lambda: self._copy(copy)}
        self._closing, self._tucked = closing or self.rest, False
        spec = [Button(str(i), label, i == 0) for i, (label, _a) in enumerate(buttons)] + ([Button("copy", "Copy", icon="copy")] if copy else [])
        self._show(Card(mood, title, note, body, tuple(spec), progress=progress, hint=hint, close=mood not in (Mood.LOADING, Mood.THINKING)), fade)

    # --- making room ---

    def _close(self) -> None:
        """The x. On a question it means: never mind all of this."""
        self.mouth.hush()
        if not self.busy:
            self._attend(0)
        if self._purpose in ("task", "steer", "instead"):
            self._dismissed()
        elif self.busy:
            self.stop()
        else:
            self._closing()

    def _clicked_away(self) -> None:
        """Somebody clicked somewhere else, so they are busy with something else. A question waits where the cloud is."""
        if self.dictation:
            return                              # that's how they say where the words should go
        if self._by_name and self._listening and (time.monotonic() - self._touched < 2.5 or self.system.full_screen_app()):
            return                              # they called because their hands are busy, and they are still talking
        if self._purpose not in ("task", "steer") and self.settings.go_on != "never" and self.system.playing():
            return                              # in a game a click is a shot, and no reason to take an answer or a question away
        self._home_window, self._left = None, time.monotonic()      # they have chosen a window, and that one keeps the keyboard
        if self._purpose == "task":
            self._draft = (self.pill.field.text(), time.monotonic())
            self._dismissed()
        elif self._purpose == "steer":
            self._dismissed()
        elif self.busy:
            if (self._asking or self._purpose == "answer") and not self._tucked:
                self._tuck_away()
        elif not [b for b in self.pill.card.buttons if not b.icon]:     # a message that asks for something stays
            self.rest()

    def _tuck_away(self) -> None:
        self.mouth.hush()
        self._stop_listening()
        self._tucked, self._attentive = True, 0.0
        if self._asking:
            self._purpose = ""
        winlook.never_activate(self.pill, True)
        self._show(Card(Mood.ASKING, "Waiting for you", clip(self._question.title if self._asking else self._asked), close=True))

    def _untuck(self) -> None:
        self._tucked = False
        self._ask_page() if self._asking else self._ask_question(self._asked)

    def _put_away(self) -> None:
        """Nobody has done anything with it for a while."""
        if self._purpose not in ("task", "steer"):
            return
        text, typed = self.pill.field.text(), time.monotonic() - self._touched
        if self._mouse_on_pill() or text and typed < 60 or self._listening and typed < 2:
            return self._unused.start()
        if text and self._purpose == "task":
            self._draft = (text, time.monotonic())
        self._dismissed()

    def _touch(self, _level: float = 1.0) -> None:
        """Somebody types or talks, so it's in use."""
        if _level > .3:
            self._touched = time.monotonic()
            if self._unused.isActive():
                self._unused.start()

    def _mouse_on_pill(self) -> bool:
        p = self.pill.mapFromGlobal(QCursor.pos())
        return self.pill.card != Card() and self.pill.capsule().adjusted(-6, -14, 6, 6).contains(p)

    # --- being called ---

    def tray_clicked(self) -> None:
        if time.monotonic() - self._left > .7:      # else this very click has just put it away
            self.summon()

    def _clicked(self) -> None:
        """On the cloud. Whoever has missed something wants to see that first."""
        self._catch_up() if self._missed and not self.busy else self.summon()

    def summon(self) -> None:
        """The hotkey, the tray icon, or a click on the cloud."""
        if self.dictation:
            return self.dictate()
        self.mouth.hush()
        self._by_name = False
        if self._rings:
            self._seen(False)
        if self._tucked:
            return self._untuck()
        if self._purpose:
            return self._dismissed()                # pressed again: put it away
        if self._asking:                            # neither yes nor no, but something else
            self._stop_listening()
            self._open_field("instead", "What should I do instead?", self._question.title)
        elif self.busy:
            self.control.pause()
            self._still.stop()
            self._open_field("steer", "Change of plan?")
        else:
            self._home_window = self.system.front_window()
            self._open_field("task", "What should I do?")
            self._warm_up()

    def suggest(self, text: str) -> None:
        """Put something into the field, for somebody who wants to try it."""
        if self.busy or self.dictation:
            return
        if self._purpose:
            self._dismissed()
        self._draft = text, time.monotonic()
        self._home_window = self.system.front_window()
        self._warm_up()
        self._open_field("task", "What should I do?", listen=False)

    def _offered(self, on: bool) -> None:
        """Somebody holds something over us."""
        if on and not (self.busy or self.dictation or self._asking or self._purpose):
            self._show(Card(Mood.LISTENING, "Drop it here", "and tell me what to do with it"))
        elif not on and self.pill.card.title == "Drop it here":
            self.rest()

    def _dropped(self, paths: list[str], text: str) -> None:
        """Files, or a piece of text. What to do with it comes next."""
        if self.busy or self.dictation or self._asking:
            return self.pill.nudge()                # one thing at a time
        typed = self.pill.field.text() if self._purpose == "task" else ""
        if self._purpose:
            self._dismissed()
        if not paths and not text.strip():
            return self.rest()
        name = Path(paths[0]).name or paths[0] if paths else ""
        what = "this" if not paths else f"these {len(paths)} things" if len(paths) > 1 else name if len(name) < 34 else f"{name[:20]}…{name[-10:]}"
        self.mouth.hush()
        self._home_window = self.system.front_window()
        self._warm_up()
        self._open_field("task", f"What should I do with {what}?")
        self._given = paths or text
        typed and self.pill.field.setText(typed)

    def _recall(self, step: int) -> None:
        """The arrow keys: what they asked for before, for asking it again or a little differently."""
        if self._purpose != "task":
            return
        if self._before is None:
            typed = self.pill.field.text()
            self._before = 0, [typed, *dict.fromkeys(reply.asked for reply in replies.recent() if reply.asked and reply.asked != typed)]
        at, wishes = self._before
        at = min(max(at + step, 0), len(wishes) - 1)
        self._before = at, wishes
        self.pill.field.setText(wishes[at])
        self._typing()

    def _open_field(self, purpose: str, hint: str, question: str = "", keyboard: bool = True, since: int | None = None,
                    listen: bool = True) -> None:
        self._purpose, self._spoken, self._closing = purpose, False, self.rest
        self._given, self._before = "", None
        self.pill.field.clear()
        self.pill.let_through(False)
        winlook.never_activate(self.pill, not keyboard)
        more = (Button("stay", "Stop listening" if self.staying else "Keep listening", icon="stay", on=self.staying),) if self.settings.ears else ()
        self._show(Card(Mood.ASKING if question else Mood.IDLE, question, field=hint, mic=True, close=True, buttons=more))
        if purpose == "task" and time.monotonic() - self._draft[1] < 300:
            self.pill.field.setText(self._draft[0])
            self.pill.field.selectAll()
        self._draft, self._touched, self._tucked = ("", 0.0), time.monotonic(), False
        if self.settings.hide_after and purpose in ("task", "steer"):
            self._unused.start(self.settings.hide_after * 1000)
        self.pill.raise_()
        if keyboard:                            # taking it from a game in full screen would close the game's window
            self.pill.activateWindow()
            QTimer.singleShot(150, self._insist)
        if self.settings.ears and listen:
            self._listen(since)

    def _insist(self) -> None:
        """Windows doesn't always hand over the keyboard when asked nicely."""
        if self._purpose and not self.pill.isActiveWindow():
            self._focus(int(self.pill.winId()))

    def _focus(self, handle: int) -> None:
        threading.Thread(target=self.system.focus, args=(handle,), name="focus", daemon=True).start()   # may take a second

    def _submitted(self, text: str) -> None:
        purpose, self._purpose = self._purpose, ""
        self._unused.stop()
        self._stop_listening()
        self.pill.field.clear()
        if purpose == "task" and not self._given and routines.find(text):
            return self.run(text)               # their own words for something come before ours
        move = "" if purpose == "task" and self.music and address.says_stop(text) else address.dances(text)
        if move is not None and purpose in ("task", "steer"):
            self._purpose = purpose
            self._dismissed()                   # nothing to think about
            self.dance(bool(move), move)
            return self._follow()
        if purpose == "instead":                # typing it is as good as clicking
            said = address.reply(text if self._spoken else f"Sky, {text}", self._question.yes)
            self._take_reply(said if self._spoken else said._replace(words=text), typed=not self._spoken)
        elif purpose == "answer":
            self._back_to_work()
            self._answers.put(text)
        elif purpose == "steer":
            self._last_card = replace(self._last_card, mood=Mood.THINKING, title=clip(text) if self._spoken else "Got it", note="")
            self._show(self._last_card)
            self._back_to_work()
            self.control.steer(text)
        elif purpose == "task":
            if self._given:
                return self.run(text)
            if dictation.starts(text):
                return self.dictate()
            if address.wants_ideas(text):
                self.rest()
                self.open_settings("What I can do")
                return self.mouth.say("Here are some ideas.") if self._speaks else None
            if what := dictation.reads(text):
                return self._read_out(what)
            if nice := address.is_kind(text):
                return self._beam(nice)
            how = address.again(text)
            if not how or not self._repeat(how):
                self.run(text)

    def _escaped(self) -> None:
        """Esc in the text field, or a click on a message."""
        self.mouth.hush()
        if self._tucked:
            self._untuck()
        elif self.busy:
            self.stop()
        else:
            self._dismissed()

    def _dismissed(self) -> None:
        purpose, self._purpose = self._purpose, ""
        self._given = ""                        # whatever they had dropped on us isn't for the next wish
        self._unused.stop()
        self._stop_listening()
        self.pill.field.clear()
        if purpose == "answer":
            self.stop()
        elif purpose == "instead":
            self._ask_page()
        elif purpose == "steer":
            self._show(self._last_card)
            self._back_to_work()
            self.control.resume()
        elif not self.busy:
            self.rest()
            if purpose == "task" and self._home_window is not None:
                self._focus(self._home_window.handle)

    def _beam(self, why: str) -> None:
        """Somebody is nice to us."""
        says = random.choice(("Anytime.", "You're welcome.", "Happy to help.") if why == "thanks" else ("Aw, thanks.", "That's kind of you.", "I like you, too."))
        self.tell(Mood.DONE, says, fade=2.4)
        self.pill.beam()
        if self._speaks:
            self.mouth.say(says)
        self._follow()

    # --- the last answer ---

    def _repeat(self, how: str) -> bool:
        """ "What did you say?" and "copy that" need no brain. False when there is nothing to repeat."""
        last = next(iter(replies.recent()), None)
        if not last or how == "copy" and time.time() - last.at > FRESH:
            return False
        self._notice(0)
        if how == "copy":
            QGuiApplication.clipboard().setText(last.said)
            self.tell(Mood.DONE, "Copied", clip(last.said), fade=2)
        else:
            self._show_reply(last, fade=5 + len(last.said) * .05)
            if self._speaks:
                self.mouth.say(last.said)
        self._follow()
        return True

    def _show_reply(self, reply: replies.Reply, note: str = "", *buttons, fade: float = 0) -> None:
        self.tell(Mood.DONE if reply.ok else Mood.ERROR, reply.said, note, *buttons, fade=fade, copy=reply.said)

    def _watch_for_somebody(self) -> None:
        """An answer is there. If nobody touches anything for a while, nobody has seen it."""
        idle = self.system.idle_for()
        if idle > AWAY and idle > time.monotonic() - self._unheard:
            self._notice(self._missed + 1)
        elif idle < time.monotonic() - self._unheard:
            self._unheard = 0.0                 # there is somebody

    def _notice(self, missed: int) -> None:
        """Put a mark on the cloud, or take it away."""
        self._missed, self._unheard = missed, 0.0
        self.pill.mark(missed > 0)

    def _catch_up(self) -> None:
        many, last = self._missed, next(iter(replies.recent()), None)
        self._notice(0)
        if not last:
            return self.summon()
        self._show_reply(last, "You missed this" if many == 1 else f"The last of {many} you missed",
                         *([("See them all", lambda: (self.rest(), self.open_settings("Replies")))] if many > 1 else []))

    # --- writing down, and reading out ---

    def _dictate_here(self) -> None:
        """The shortcut for it."""
        if not self.busy and not self._purpose:
            self._home_window = None            # the window they are in has the keyboard already
            self.dictate()

    def dictate(self) -> None:
        """Type what somebody says, where the cursor is, until they say that's it. Called again it means just that."""
        if self.dictation:
            return self.dictation.finish()
        if not self.settings.ears:
            return self.offer_ears()
        if self.busy:
            return
        home, self._home_window = self._home_window, None
        self._purpose = ""
        self._unused.stop()
        self.pill.field.clear()
        self.mouth.hush()
        self._stop_listening()
        self.ears = self.ears or self.system.ears(self.settings)
        self._listening = threading.Event()     # nobody else pays attention now, not even to our name
        self.watcher.guard(True)                # so that Esc ends it
        winlook.never_activate(self.pill, True)
        self.tell(Mood.LISTENING, "I'm writing", "Say “that's it” when you're done", ("Done", self.dictate), closing=self.dictate)
        self.dictation = dictation.Dictation(
            self.ears, self.desktop, self.control, self._level.emit, lambda words: self.ui(self._wrote, words), lambda *what: self.ui(self._has_written, *what),
            self.ears.place if self._spoken else None, lambda: home and self.system.focus(home.handle))
        self._spoken = False

    def _after_dictation(self, call) -> bool:
        """Whether something has to wait until dictation has ended, which it does now."""
        if self.dictation:
            self._then = call
            self.dictation.stop()
        return bool(self.dictation)

    def _wrote(self, words: str) -> None:
        if self.dictation:
            self._show(replace(self.pill.card, note=words if len(words) < 44 else "…" + words[-43:].lstrip()))

    def _has_written(self, why: str, wish: str) -> None:
        """It's over: for a reason, because they want something else from us, or just so."""
        text, self.dictation = self.dictation.text.strip(), None
        count, (then, self._then) = len(text.split()), (self._then, None)
        self._stop_listening()
        self.watcher.guard(False)
        if then and not why:
            then()
        elif why:
            self.tell(Mood.ERROR, why, "", copy=text, fade=9)
        elif wish:
            self.rest()
            self._home_window = self.system.front_window()
            self._wish(wish)
        elif text:
            self.tell(Mood.DONE, f"{count} word{'s' * (count != 1)} written", "", copy=text, fade=4)
        else:
            self.rest()

    def _read_out(self, what: str) -> None:
        """Say what is selected, what is on the page, or what is on the clipboard."""
        home, self._home_window = self._home_window, None
        self._warming and self._warming.set()   # this needs no brain, and a big one takes a minute to load
        self.tell(Mood.THINKING, "Let me see")

        def job() -> None:
            text = why = ""
            self.control.begin()
            try:
                if home:
                    self.system.focus(home.handle)
                text = self.system.clipboard() if what == "clipboard" else self.desktop.selected(copy=True) if what == "selection" else ""
                if not text.strip() and what != "clipboard":
                    text = dictation.prose(self.desktop.read())
            except (DesktopError, Interrupted, Stopped) as problem:
                why = str(problem)
            finally:
                self.control.end()
            self.ui(self._say_it, text.strip(), why)
        self._jobs.put(job)

    def _say_it(self, text: str, why: str) -> None:
        if self.busy or self._purpose:
            return                              # they want something else by now
        if not text:
            return self.tell(Mood.ERROR, "There's nothing I can read out here", why or "Select some text first", fade=4)
        self.tell(Mood.DONE, clip(" ".join(text.split())), "Esc stops me", ("Stop", lambda: (self.mouth.hush(), self.rest())), fade=2)     # it stays while we talk
        self.mouth.say(text[:ALOUD])

    # --- a task ---

    def run(self, task: str) -> None:
        self._warming and self._warming.set()
        self.busy, self._hold, self._steps = True, False, 0
        self._rest.stop()
        spoken = self._spoken                   # then show what we understood
        given, self._given = self._given, ""
        self._last_card = Card(Mood.THINKING, clip(task) if spoken else "Thinking", esc=True)
        self._show(self._last_card)
        self.control.begin()                    # from here on, stop, pause and a change of plan count
        self._goes_on()
        self._back_to_work()
        self._look_again.stop()
        self._jobs.put(lambda: self._do(task, spoken, given))

    def dance(self, on: bool = True, move: str = "") -> None:
        """Dance to whatever the PC plays, or stop it. It goes on whenever there is nothing else to do."""
        if self._after_dictation(lambda: self.dance(on, move)):
            return
        if on:
            log.info("dancing")
            if not self.music:
                self.music, self._played = self.system.music(), False
            self._danced, self._on_top, self._unseen = time.monotonic(), self.system.full_screen_app(), 0
            self.pill.dance(self.music, move)
        else:
            self._bow()
        if not self.busy:
            self.rest()

    def _bow(self) -> None:
        if self.music:
            log.info("enough dancing")
            self.music.close()                  # it still knows the beat, for the bow
            self.music = None
            self.pill.dance(None)

    def _song_is_over(self) -> bool:
        quiet = self.music.quiet
        return quiet > SONG_OVER and (self._played or time.monotonic() - self._danced > AT_LEAST)

    # --- what is due ---

    def _look_at_the_clock(self) -> None:
        """Twice a second. It costs next to nothing, because the file is only read after a change."""
        now = time.time()
        if self._set_times != reminders.changes():
            self._set_times, self._pending = reminders.changes(), reminders.pending()
            self.system.wake_at(self._pending[0].at if self._pending else 0)
        if self._pending and self._pending[0].at <= now:
            for due in reminders.take_due(now):
                late = now - due.at > LATE
                log.info("%s %s is due", "an" if due.kind == "alarm" else "a", due.kind)
                if all((one.id, one.made) != (due.id, due.made) for one, _late in self._due):       # what comes back every minute waits there once
                    self._due.append((due, late))
                if not late:
                    self.system.stay_awake()
                    long = WAKES if due.kind == "alarm" else RINGS
                    self._ring_until = max(self._ring_until, time.monotonic() + long)
                    self._sound(True)
                    self._quiet.start(long * 1000)
        self.pill.count_down(next((reminders.short(due.at - now) for due in self._pending if due.kind == "timer" and due.at > now), ""))
        if self._rings and self.pill.card != self._bell and not self._listening:
            self._rings = False                 # something else took its place, so it comes back in a moment
        if self._due and not self._rings and not self.busy and not self._purpose and not self._listening and (
                self.pill.card == Card() or time.monotonic() - self._since > 4):
            self._show_due()

    def _sound(self, on: bool) -> None:
        if on != self._sounds:
            self._sounds = on
            self.system.chime(on)

    def _show_due(self) -> None:
        due, late = self._due[0]
        self._rings = True
        if time.monotonic() < self._ring_until:
            self._sound(True)                   # it may have gone quiet to hear somebody out who wasn't talking to us
        was = datetime.fromtimestamp(due.at)
        day = clock.day_of(was.date()).replace("Yesterday", "yesterday")
        self.tell(Mood.ASKING, reminders.title(due), f"This was for {'' if day == 'Today' else f'{day} at '}{clock.time_of(was)}" if late else "",
                  ("Okay", self._seen), ("In 5 minutes", lambda: self._snooze(300)), closing=self._seen)
        self._bell = self.pill.card
        if self.settings.talk_back == "always" or self.settings.talk_back != "never" and self.settings.ears:
            QTimer.singleShot(1100, lambda: self._rings and self._due and self._due[0][0] is due and self.mouth.say(reminders.title(due)))
        self._attend(RINGS, anything=True)          # "okay" is enough

    def _seen(self, then: bool = True) -> None:
        """Somebody has heard it. then: put the card away, too, or show the next one."""
        self._sound(False)
        self._quiet.stop()
        self._rings, self._ring_until = False, 0.0
        self._due.pop(0)
        self._attend(0)
        if then:
            self.mouth.hush()
            self.rest()

    def _snooze(self, seconds: float) -> None:
        due = self._due[0][0]
        self._seen()
        reminders.add(due.kind, time.time() + seconds, due.what)
        self.tell(Mood.DONE, f"Again in {reminders.spoken(seconds)}", fade=2.2)

    def _answer_bell(self, words: str) -> bool:
        """Somebody said something while a bell was ringing. True if that was all it was about."""
        seconds = address.about_bell(words)
        self._seen() if not seconds else self._snooze(seconds)
        return seconds is not None

    # --- hands on ---

    def _back_to_work(self) -> None:
        """Hands off for the user, hands on for the agent."""
        self._hold = self._tucked = False
        winlook.never_activate(self.pill, True)
        self.pill.let_through(True)
        self.watcher.guard(True)
        self._attend(math.inf if self._spoken else 0)       # whoever has talked to us can go on talking while we work

    def stop(self) -> None:
        self.control.stop()
        self.mouth.hush()
        self._ring_until = 0.0
        self._sound(False)
        self._bow()

    def _on_user(self, kind: str) -> None:
        """The user touched the mouse or keyboard while a task is running."""
        if self.dictation and kind == "escape":
            self.control.stop()
            self.dictation.stop()
        if not self.busy:
            return
        if kind == "escape":
            return self.stop()
        if self._purpose or self._asking or (kind == "click" and self._mouse_on_pill()):
            return
        self._goes_on()
        if self.control.touched(kind) or self.control.paused and not self.control.goes_on:
            self._step_aside(kind)              # otherwise it's only thinking, and there is nothing to fight over

    def _goes_on(self) -> None:
        """Are the user's hands on the mouse and the keyboard no reason to wait? Once they play, that is so for the whole task, even
        if it takes them out of the game for a moment."""
        how = self.settings.go_on
        self.control.goes_on = self.control.goes_on or how == "always" or how == "games" and self.system.playing()

    def _step_aside(self, kind: str = "click") -> None:
        """We want the same mouse as the user, and it is theirs."""
        if not self.busy:
            return
        self.control.pause()
        fresh = self.pill.card.mood != Mood.PAUSED
        if kind != "move" and not self._hold:
            self._hold = fresh = True
        if fresh:
            self.pill.let_through(False)
            self.aim.hide()
            self.tell(Mood.PAUSED, "You've got the wheel", "" if self._hold else "I'll carry on when your mouse is still",
                      ("Keep going", self._keep_going), ("Stop", self.stop))
        self._still.start()

    def _mouse_is_still(self) -> None:
        if not self.busy or not self.control.paused or self._hold or self._purpose or self._asking:
            return
        if self._mouse_on_pill():
            self._still.start()
        else:
            self._keep_going()

    def _keep_going(self) -> None:
        self._show(self._last_card)
        self._back_to_work()
        self.control.resume()

    def _on_mood(self, mood: Mood, text: str) -> None:
        if not self.busy or self._asking or self._purpose or self.control.paused:
            return
        if mood in (Mood.DONE, Mood.ERROR, Mood.IDLE, Mood.ASKING):
            return                              # _finished says it better in a moment, and so does the question itself
        if mood == Mood.ACTING:
            self._steps += 1
            self._last_card = Card(mood, text, note=f"Step {self._steps}", esc=True)
        elif mood == Mood.THINKING and (self._steps or self._spoken) and text in ("", "Thinking"):
            self._last_card = replace(self._last_card, mood=mood)       # keep saying what it did; only the ball changes
        else:
            self._last_card = Card(mood, text or "Thinking", esc=True)
        self._show(self._last_card)
        if mood == Mood.THINKING:
            self._ponder.start()

    def _still_thinking(self) -> None:
        if self.busy and self.pill.card.mood == Mood.THINKING:
            self._last_card = replace(self._last_card, title="Thinking")
            self._show(self._last_card)

    def _on_target(self, rect: Rect) -> None:
        spot = to_logical(rect)
        c = spot.center()
        self.pill.look_at(c.x(), c.y())
        self.aim.at(spot)

    # --- a yes or a no, clicked or said ---

    def _ask_approval(self, a: Approval) -> None:
        self._asking, self._purpose = True, ""
        self._question, self._pages, self._page = a, pages(a.detail), 0
        self._attentive = time.monotonic() + ATTENTIVE
        self._attend(-math.inf)                 # words without our name are answers now, not wishes
        self._still.stop()
        self.pill.field.clear()
        self.pill.look_at(None)
        self._ask_page(aloud=self._speaks)

    @property
    def _speaks(self) -> bool:
        """Whether what comes now is said out loud, too."""
        return self.settings.talk_back == "always" or self.settings.talk_back == "when_spoken_to" and self._spoken

    def _asked_aloud(self, a: Approval) -> None:
        """The question was heard, so from now on an answer may come."""
        if self._asking and a is self._question and not self._tucked and not self._purpose:
            self._attentive = time.monotonic() + ATTENTIVE
            self._hear_answer()

    def _ask_page(self, turn: int = 0, aloud: bool = False) -> None:
        """The yes button only shows up once everything has been on screen."""
        self._page += turn
        a, n, count = self._question, self._page, len(self._pages)
        winlook.never_activate(self.pill, True)
        self.pill.let_through(False)
        no, note = ("Don't", lambda: self._answer(False)), f"Page {n + 1} of {count}" if count > 1 else ""
        self._turned = time.monotonic() if turn else 0.0
        yes = (a.yes, self._agree) if n == count - 1 else ("Read on", lambda: self._ask_page(1))
        self.tell(Mood.ASKING, a.title, note, yes, no, body=self._pages[n], hint=self._how_to_say())
        if aloud:                               # one after the other, or it would hear itself
            self.mouth.say(a.title, then=lambda: self.ui(self._asked_aloud, a))
        else:
            self._hear_answer()

    def _agree(self) -> None:
        """A click on yes. The second half of a double click on "Read on" is none."""
        if time.monotonic() - self._turned > SEEN:
            self._answer(True)

    def _how_to_say(self) -> str:
        """What stands beside the buttons for those who'd rather talk."""
        a = self._question
        if not self._can_talk or self._page < len(self._pages) - 1:
            return ""
        if not self._may_say(a):
            return "" if self.settings.say_yes == "never" else "This one needs a click"
        named = a.kind in RISKY or time.monotonic() > self._attentive
        if named and self.wake is None:
            return ""
        return f"or say “Sky, {a.yes[:1].lower() + a.yes[1:]}”" if named else f"or say “{a.yes}”"

    @property
    def _can_talk(self) -> bool:
        return self.settings.ears and (self.wake is not None or self._spoken)

    def _may_say(self, a: Approval, named: bool = True) -> bool:
        """Whether a yes out loud is enough for this. What can do harm needs our name in it, and paying always a click:
        anybody in the room can talk."""
        how = self.settings.say_yes
        return how != "never" and (a.kind not in RISKY or how == "most" and a.kind != "pay" and named)

    def _hear_answer(self, since: int | None = None) -> None:
        """Somebody may answer out loud. Right after the question they don't have to say our name for that."""
        soon = time.monotonic() < self._attentive
        if self._asking and self._can_talk and not self._listening and (since is not None or soon):
            self._name_due = not soon
            self._listen(since, self._answered, self._question.yes)

    def _answered(self, text: str, cancel: threading.Event) -> None:
        if cancel is self._listening:
            self._stop_listening()
            if self._asking:
                said = address.reply(text, self._question.yes)
                if self._name_due and not said.named and said.kind in ("yes", "change"):
                    said = said._replace(kind="almost")         # it only sounded like our name. "Send it!" is something people shout
                self._take_reply(said)

    def _take_reply(self, said: address.Reply, typed: bool = False) -> None:
        if said.kind:
            log.info("the answer to the question: %s", said.kind)
        if said.kind == "yes" and self._page < len(self._pages) - 1:
            return self._ask_page(1)
        if said.kind == "yes" and (typed or self._may_say(self._question, said.named)):
            return self._answer(True)
        if said.kind == "no":
            return self.stop() if address.says_stop(said.words) else self._answer(False)
        if said.kind == "change":               # the agent finds these words waiting when it hears that this wasn't a yes
            self._last_card = replace(self._last_card, mood=Mood.THINKING, title=clip(said.words))
            self.control.steer(said.words)
            return self._answer(False)
        if said.kind == "called":
            self._attentive = max(self._attentive, time.monotonic() + 10)
        self._ask_page()
        if said.kind in ("yes", "almost"):      # heard, but it takes a click, or the words on the button
            self.pill.nudge()

    def _answer(self, yes: bool) -> None:
        if self._asking:
            self._asking = False
            self.mouth.hush()
            self._stop_listening()
            self._show(self._last_card)
            self._back_to_work()
            self._answers.put(yes)

    def _ask_question(self, question: str) -> None:
        self._asked, aloud = question, self._speaks
        self._still.stop()
        self.pill.look_at(None)
        self._open_field("answer", "Your answer", question, keyboard=not self.system.full_screen_app(), listen=not aloud)
        if aloud:
            self.mouth.say(question, then=lambda: self.ui(self._question_heard, question))

    def _question_heard(self, question: str) -> None:
        if self._purpose == "answer" and question == self._asked and self.settings.ears and not self._listening and not self._tucked \
                and not self.pill.field.text():
            self._listen()

    def _finished(self, o: Outcome) -> None:
        if self._purpose == "steer" and self.pill.field.text():
            self._draft = self.pill.field.text(), time.monotonic()      # it comes too late for that, but not for the next wish
        self.busy = self._asking = self._hold = self._tucked = False
        self._purpose = ""
        self._stop_listening()
        self._still.stop()
        self.watcher.guard(False)
        self.pill.look_at(None)
        self.pill.field.clear()
        self.pill.let_through(False)
        winlook.never_activate(self.pill, True)
        self._rest.start()
        plan, late = self.settings.brain == "claude", " ".join(self.control.take_steering())
        if plan and (o.thoughts or o.status == "done"):
            usage.wish(free=not o.thoughts)
            self._look_again.start()
        if o.status == "stopped":
            self._follow()
            return self.tell(Mood.PAUSED, "Stopped", fade=1.4)
        if o.status == "ignored":               # that wasn't for us, so we were never here
            self._follow()
            return self.run(late) if late else self.rest()
        quiet = o.small and self.settings.skip_small
        long = len(o.text) > 90
        note = f"{o.steps} step{'s' * (o.steps != 1)}, {o.seconds:.0f} second{'s' * (round(o.seconds) != 1)}" if o.steps and not long else ""
        if note and self.settings.brain != "local":
            note += f", {usage.short(o.tokens)} tokens" if o.tokens else ", no tokens" if not o.thoughts else ""
        copy = o.text if len(o.text) > 60 else ""
        if o.status == "done":
            self.tell(Mood.DONE, o.text, note, fade=1.6 if self.music else 3 if quiet and self._spoken else 5 + len(o.text) * .05, copy=copy)
        elif self.brain is None:
            self.tell(Mood.ERROR, "I can't reach my brain", "", ("Fix it", self.choose_brain), ("Later", self.rest), body=o.text)
        else:
            self.tell(Mood.ERROR, o.text, "", fade=9 + len(o.text) * .05, copy=copy)
        aloud = self._speaks and not quiet
        if not aloud and not o.small and self.system.full_screen_app():
            self._notice(self._missed + 1)      # behind a game nobody sees anything
        elif not o.small and not (aloud and o.seconds < AWAY):
            self._unheard = time.monotonic()
        if aloud:
            self.mouth.say(o.text, then=lambda: self.ui(self._follow, o.text))
        self._follow(o.text)
        if late:                                # they said something more when it was too late for that task, so it's the next one
            QTimer.singleShot(0 if aloud or quiet else 2200, lambda: self.busy or self._purpose or self.run(late))

    def _follow(self, text: str = "") -> None:
        """For a moment nobody has to say our name to go on. If we have asked them something, anything they say is an answer."""
        if not self.busy:
            self._attend(AFTER if self._spoken else 0, text.rstrip().endswith("?"))

    def _attend(self, seconds: float, anything: bool = False) -> None:
        """For so long, words count without our name in front of them, and that can be seen. While we stay, they always do."""
        if self.staying and seconds >= 0:
            seconds = math.inf
        elif self.settings.listen_on == "no":
            seconds = min(seconds, 0)
        on = self.wake is not None and seconds > 0
        if self.wake:
            self.wake.follow(seconds, anything)
        self._enough.stop()
        self.pill.attend(on)
        if on and not math.isinf(seconds):
            self._enough.start(round(seconds * 1000))

    def stay(self, on: bool) -> None:
        """Listen to everything from now on, name or not. Or go back to waiting for the name."""
        if on and not self.settings.ears:
            return self.offer_ears()
        if self._after_dictation(lambda: self.stay(on)):
            return None
        self.staying = on
        if on == (self.wake is None) or not on and not self.settings.wake:
            self._tune_in()                     # somebody who doesn't use the name has the microphone off otherwise
        self._alone.start() if on and self.settings.listen_on != "always" else self._alone.stop()
        log.info("listening to everything" if on else "waiting for my name again")
        if self.busy:
            return self._attend(math.inf if self._spoken else 0)
        self._purpose = ""
        self._stop_listening()
        self.pill.field.clear()
        winlook.never_activate(self.pill, True)
        self._attend(0)
        if on:
            self.tell(Mood.LISTENING, "I'm listening", "Say “that's it” when you're done", fade=3.5)
        else:
            self.tell(Mood.PAUSED, "Okay, not listening any more", "Say “Sky” when you need me" if self.settings.wake else "", fade=2.4)

    def _wait(self, on: bool) -> None:
        """"Hold on", and "go on"."""
        if on:
            self.control.pause()
            self._hold = True
            self._still.stop()
            self.pill.let_through(False)
            self.aim.hide()
            self.tell(Mood.PAUSED, "Holding on", "Say “go on” when I can carry on", ("Keep going", self._keep_going), ("Stop", self.stop))
        elif self.control.paused:
            self._keep_going()

    def _copy(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        card = self.pill.card
        self._show(replace(card, buttons=tuple(replace(b, icon="check") if b.id == "copy" else b for b in card.buttons)), fade=2)

    def _pressed(self, id: str) -> None:
        if id == "mic":
            if self._listening:
                self._stop_listening()
                self._show(replace(self.pill.card, mood=Mood.IDLE, field="What should I do?"))
            elif self.settings.ears:
                self._listen()
            else:
                self.offer_ears()
        elif id == "close":
            self._close()
        elif id == "stay":
            self.stay(not self.staying)
        elif action := self._actions.get(id):
            action()

    # --- called on the agent's thread ---

    def _work(self) -> None:
        while (job := self._jobs.get()) is not None:
            try:
                job()
            except Exception:
                log.exception("a background job failed")

    def _do(self, task: str, spoken: bool = False, given: list[str] | str = "") -> None:
        begun = time.monotonic()
        try:
            if self._home_window is not None:       # the keyboard goes back to what the user was doing
                self.system.focus(self._home_window.handle)
            agent = self._wake_brain(at_least=True)
            with_it = {"given": given if isinstance(given, str) else handed(given)} if given else {}
            outcome = Outcome("stopped", "Stopped.") if self.control.stopped else agent.run(task, spoken, **with_it)
        except BrainError as e:
            outcome = Outcome("failed", str(e))
        except Exception:
            log.exception("the task crashed")
            outcome = Outcome("failed", "Something broke inside me. The details are in data/log.txt.")
        finally:
            stopped = self.control.stopped
            self.control.end()
        if stopped:
            outcome = Outcome("stopped", "Stopped.")
        log.info("task %s after %d steps, %.1f s", outcome.status, outcome.steps, time.monotonic() - begun)
        if outcome.status in ("done", "failed"):
            replies.keep(task, outcome.text, outcome.status == "done")
            self.ui(self.replied.emit)
        self.ui(self._finished, outcome)

    def _wake_brain(self, at_least: bool = False) -> Agent:
        """Whoever does the work. at_least: even if there is no brain, because many things need none."""
        if self.brain is None:
            try:
                self.brain = open_brain(self.settings)
            except BrainError as problem:
                if not at_least:
                    raise
                log.info("no brain")
                return Agent(self.desktop, Nobody(str(problem)), self.control, self, self.settings)     # and next time we look again
            self.agent = Agent(self.desktop, self.brain, self.control, self, self.settings)
            log.info("brain: %s", self.brain.label)
        return self.agent

    def on_mood(self, mood: Mood, text: str) -> None:
        self.ui(self._on_mood, mood, text)

    def on_target(self, rect: Rect, label: str) -> None:
        self.ui(self._on_target, rect)

    def on_dance(self, on: bool) -> None:
        self.ui(self.dance, on)

    def approve(self, approval: Approval) -> bool:
        return self._wait_for(self._ask_approval, approval)

    def ask(self, question: str) -> str:
        return self._wait_for(self._ask_question, question)

    def _wait_for(self, show, what):
        while not self._answers.empty():
            self._answers.get_nowait()          # an answer to something older
        self.ui(show, what)
        while True:
            if self.control.stopped:
                raise Interrupted
            try:
                return self._answers.get(timeout=.05)
            except queue.Empty:
                pass

    # --- brain housekeeping ---

    def _warm_up(self) -> None:
        """Get the brain ready while the user is still talking."""
        self._warming = cancel = threading.Event()
        if self.settings.talk_back != "never":
            self.mouth.get_ready()

        def job() -> None:
            if not cancel.is_set():
                try:
                    self._wake_brain()
                    self.brain.warm_up(cancel)
                except (BrainError, Interrupted):
                    pass                        # said properly when the task starts
        self._jobs.put(job)
        self._look_at_plan()

    def _look_at_plan(self) -> None:
        """Have usage.py see how full the plan is, before a wish and some time after it."""
        def job() -> None:
            look = getattr(self.brain, "look_at_plan", None)
            if look and not self.busy:
                look()
        if self.settings.brain == "claude":
            self._jobs.put(job)

    def forget_brain(self) -> None:
        """Settings changed: open the right one next time."""
        def job() -> None:
            old, self.brain, self.agent = self.brain, None, None
            if old:
                old.close()
        self._jobs.put(job)

    def _go_to_sleep(self) -> None:
        """Nobody has asked for anything in a while: give the memory back."""
        self.forget_brain()
        self.mouth.rest()
        if self.wake is None:
            self.ears = None

    # --- voice ---

    def _listen(self, since: int | None = None, then=None, button: str = "", aside: bool = False) -> None:
        """Hear what somebody says, from now on or from a place in the sound where they began. With the yes button of a
        question, and aside, while we work, it does so without a word, and what is on the card stays there."""
        self.mouth.hush()
        if self.ears is None:
            self.ears = self.system.ears(self.settings)
        self._listening = cancel = threading.Event()
        if not button and not aside:
            self._show(replace(self.pill.card, mood=Mood.LISTENING, field="Listening…"))
        ears, exactly = self.ears, {"raw": True} if self._purpose == "answer" else {}       # what they answer is for the brain, in their words

        def job() -> None:
            try:
                for _ in range(20):             # don't transcribe our own voice
                    if not self.mouth.speaking:
                        break
                    cancel.wait(.05)
                text = ears.listen(self._level.emit, cancel, since=since, button=button, **exactly)
                self.ui(then or self._heard, text, cancel)
            except Exception as e:              # EarsError carries a sentence for the user
                if type(e).__name__ != "EarsError":
                    log.exception("listening failed")
                self.ui(self._deaf, str(e) if type(e).__name__ == "EarsError" else "I couldn't use the microphone.", cancel)
        threading.Thread(target=job, name="ears", daemon=True).start()

    def _stop_listening(self) -> None:
        if self._listening:
            self._listening.set()
            self._listening = None
        self.pill.set_level(0)

    def _typing(self) -> None:
        self._touch()
        self.mouth.hush()
        if self._listening:
            self._stop_listening()
            self._show(replace(self.pill.card, mood=Mood.ASKING if self.pill.card.title else Mood.IDLE))

    def _heard(self, text: str, cancel: threading.Event) -> None:
        if cancel is not self._listening:
            return
        self._stop_listening()
        words = address.words_for_us(text) or text if text else ""
        if words and address.words_for_us(words) == "":
            self._listen(self.ears.place)       # only our name again. Yes, still here
        elif words:
            self._spoken = True
            self._submitted(words)
        elif self._by_name and self._purpose != "answer":
            self._dismissed()                   # called and then nothing: go away again
        else:
            hint = {"answer": "Your answer", "steer": "Change of plan?", "instead": "What should I do instead?"}.get(self._purpose, "What should I do?")
            self._show(replace(self.pill.card, mood=Mood.IDLE, field=hint))

    # --- being called by name ---

    def _tune_in(self) -> None:
        """Start or stop waiting for our name, as the settings say."""
        if self.wake:
            self.wake.close()
            self.wake = None
        if not (self.settings.ears and (self.settings.wake or self.staying)):
            return self.pill.attend(False)
        self.ears = self.ears or self.system.ears(self.settings)
        echo = self.mouth.echo
        self.wake = self.system.wake(self.ears, lambda: self._listening is not None or self.mouth.speaking and not echo.around,
                                     lambda since, words: self.ui(self._called, since, words), lambda words: self.ui(self._overheard, words),
                                     lambda why: self.ui(self._cant_wait, why), lambda: self.ui(self.pill.prick_up), echo, self.mouth.hold, self._murmur.emit)
        self._attend(math.inf if self.busy and self._spoken else 0)

    def _cant_wait(self, why: str) -> None:
        """Nobody can call us. That's worth a word, but not in the middle of something."""
        if self.wake and not self.busy and self.pill.card in (Card(), self._waiting) and not self.system.full_screen_app():
            self.tell(Mood.ERROR, "I can't hear you say “Sky”", "", ("OK", self.rest), ("Settings", self.open_settings), body=why, fade=15)

    def _offer(self) -> None:
        """Things worth having that take a yes. One at a time, and each of them only once."""
        self._offer_wake()
        self._offer_voice()
        self._offer_updates()

    def _offer_voice(self) -> None:
        s = self.settings
        if s.voice_offered or self.busy or self.pill.card != Card() or not (s.ears or s.talk_back != "never"):
            return
        if self.mouth.natural.possible and not self.mouth.natural.installed():
            s.voice_offered = True
            self.tell(Mood.ASKING, "Want me to sound like a person?", "", ("Get the voice", self._new_voice), ("No thanks", self._keep_voice),
                      body=f"One download, {MEGABYTES} MB, and I talk like {SOMEBODY}: British, and quick with it. It all happens on this PC. "
                           "Seventeen others are in Settings.", closing=self._keep_voice)

    def _offer_updates(self) -> None:
        s = self.settings
        if s.updates_offered or s.updates or self.busy or self.pill.card != Card() or not self.can_update():
            return
        s.updates_offered = True

        def answer(yes: bool) -> None:
            s.updates = yes
            s.save()
            self.rest()
        self.tell(Mood.ASKING, "Shall I tell you when there's a new Sky?", "", ("Yes, please", lambda: answer(True)), ("No", lambda: answer(False)),
                  body="I'd ask GitHub once a day. Nothing about you goes along.", closing=lambda: answer(False))

    # --- a new version ---

    def can_update(self) -> bool:
        return self.system.updates()

    def look_for_updates(self, then=None) -> None:
        """Ask GitHub. then gets the news, or None and why there is none. Without it: only say something when there is something new."""
        def job() -> None:
            try:
                news, why = updates.look(), ""
            except updates.UpdateError as problem:
                news, why = None, str(problem)
            except Exception as problem:
                log.warning("looking for updates: %s", type(problem).__name__)
                news, why = None, "Something went wrong with that."
            self.ui(then or self._offer_news, news, why)
        self.settings.updates_looked = int(time.time())
        self.settings.save()                # so that it's once a day, and not at every start
        threading.Thread(target=job, name="updates", daemon=True).start()

    def _offer_news(self, news, _why: str = "") -> None:
        if not news or news.version == self._declined or self.busy or self._purpose or self._due or self.pill.card != Card():
            return
        self._declined, mine = news.version, updates.changed()      # until the next start
        self.tell(Mood.ASKING, f"Sky {news.version} is here", f"You have {__version__}", *([] if mine else [("Update", lambda: self.update_to(news))]),
                  ("What's new", lambda: (QDesktopServices.openUrl(QUrl(news.page)), self.rest())), ("Later", self.rest),
                  body="You have changed my source, and an update would undo that. So this one is up to you." if mine else "")

    def update_to(self, news) -> None:
        """Get it, check it, and let it take our place."""
        if updates.changed():
            QDesktopServices.openUrl(QUrl(news.page))
            return self.rest()
        cancel, last = threading.Event(), [0.0]

        def show(done: float) -> None:
            self._progress(f"Getting Sky {news.version}", done, f"{news.size / 1e6:.0f} MB", cancel)

        def progress(done: float) -> None:
            if time.monotonic() - last[0] > .25:
                last[0] = time.monotonic()
                self.ui(show, done)

        def tried(work) -> None:
            try:
                work()
            except Exception as problem:
                why = str(problem) if isinstance(problem, updates.UpdateError) else "Everything is as it was."
                isinstance(problem, updates.UpdateError) or log.exception("the update failed")
                self.ui(self._when_free, lambda: self.tell(Mood.ERROR, "The update didn't work", "", ("Open the page", lambda: (QDesktopServices.openUrl(QUrl(news.page)), self.rest())),
                                                           ("Okay", self.rest), body=why))

        def get() -> None:
            archive = updates.fetch(news, progress, cancel)
            if archive is not None:
                updates.unpack(archive, updates.folder())
                self.ui(self._when_free, change)

        def change() -> None:
            self.tell(Mood.LOADING, f"Changing into Sky {news.version}", "I'll be back in a moment")
            threading.Thread(target=tried, args=(lambda: (updates.hand_over(updates.folder()), self.ui(self._when_free, self.quit)),), name="update", daemon=True).start()
        show(0.0)
        threading.Thread(target=tried, args=(get,), name="update", daemon=True).start()

    def update_failed(self) -> None:
        self.tell(Mood.ERROR, "The update didn't work", "", ("Okay", self.rest), body="Something was in the way, so I'm still the old one, and everything is as it was. Try again later.")

    def _say_hello(self) -> None:
        """The first start of a new version."""
        if self.settings.seen_version == __version__:
            return
        self.settings.seen_version = __version__
        self.settings.save()
        if self.pill.card == Card() and not self.busy:
            self.tell(Mood.DONE, f"I'm Sky {__version__} now", "I have learned a few things", ("Show me", lambda: (self.rest(), self.open_settings("What I can do"))),
                      ("Okay", self.rest))

    def _keep_voice(self) -> None:
        self.settings.save()
        self.rest()

    def _new_voice(self) -> None:
        """Yes, please."""
        self.settings.save()
        cancel = threading.Event()

        def show(done: float) -> None:
            self._progress("Learning to talk", done, f"{MEGABYTES} MB", cancel)

        def there() -> None:
            s = self.settings
            s.voice = s.voice if s.voice in PEOPLE else SOMEBODY
            s.talk_back = "when_spoken_to" if s.talk_back == "never" else s.talk_back       # that was about the old voice
            s.save()
            self.mouth.use(s.voice)
            self._when_free(lambda: (self.mouth.say(HELLO), self.tell(Mood.DONE, "This is my new voice", "The others are in Settings, under Voice", fade=6)))

        def failed(why: str) -> None:
            self._when_free(lambda: self.tell(Mood.ERROR, "That download didn't work", "", ("Try again", self._new_voice), ("Later", self.rest), body=why))
        show(0.0)
        self.fetch_voice(show, there, failed, cancel)

    def fetch_voice(self, show, there, failed, cancel: threading.Event) -> None:
        """Get the natural voice onto this PC. The three are called on Qt's thread, and none of them after a cancel."""
        last = [0.0]

        def progress(done: float) -> None:
            if time.monotonic() - last[0] > .25:
                last[0] = time.monotonic()
                self.ui(lambda: cancel.is_set() or show(done))

        def job() -> None:
            try:
                self.mouth.natural.download(progress, cancel)
                self.ui(lambda: cancel.is_set() or there())
            except Exception as e:
                log.warning("the voice didn't come: %s", e)
                self.ui(lambda why=str(e)[:200]: cancel.is_set() or failed(why))
        threading.Thread(target=job, name="download", daemon=True).start()

    def _offer_wake(self) -> None:
        if self.settings.ears and not self.settings.wake and not self.settings.wake_offered and not self.busy and self.pill.card == Card():
            self._ask_about_name()

    def _ask_about_name(self) -> None:
        self.settings.wake_offered = True
        self.tell(Mood.ASKING, "Want me to come when you say “Sky”?", "",
                  ("Sure", lambda: self.wake_up(True)), ("No thanks", lambda: self.wake_up(False)),
                  body="Then you can say “Sky, open Spotify” without touching anything. The microphone stays on for that. "
                       "I listen for my name on this PC, and what you say to others stays here.", closing=lambda: self.wake_up(False))

    def wake_up(self, on: bool) -> None:
        if self._after_dictation(lambda: self.wake_up(on)):
            return
        self.settings.wake, self.settings.wake_offered = on, True
        self.settings.save()
        self._tune_in()
        if getattr(self, "_first", False):
            return self._after_ears()           # the rest of the welcome
        self.tell(Mood.DONE, "Say “Sky” when you need me", "“Sky, what time is it?”", fade=5) if on else self.rest()
        self._waiting = self.pill.card

    def _called(self, since: int, words: str = "") -> None:
        """Somebody said our name. They may go on, or wait for us to look up. If we were talking, that ends it."""
        self._cut_off = self.mouth.speaking
        if self.busy and address.says_stop(words):
            return self.stop()                  # no need to hear the rest of that
        if self._listening:
            return
        if self._asking and not self._purpose:
            return self._hear_answer(since)
        if self._tucked:
            return self._open_field("answer", "Your answer", self._asked, keyboard=False, since=since)
        if self._purpose:                       # the field is open already
            return self._listen(since)
        self._by_name, self._touched, self._closing = True, time.monotonic(), self.rest
        self._sound(False)                      # or we wouldn't hear a word
        if self.busy:                           # we can listen and work at the same time
            self.pill.attend(True)
            return self._listen(since, self._understood, aside=True)
        self._home_window = self.system.front_window()
        self._warm_up()
        self.pill.let_through(False)
        self._show(Card(Mood.LISTENING, field="Listening…", mic=True, close=True))
        self._listen(since, self._understood)

    def _understood(self, text: str, cancel: threading.Event) -> None:
        """What they said, name and all. By now it's clear whether it was for us."""
        if cancel is not self._listening:
            return
        self._stop_listening()
        words = address.words_for_us(text)
        if self._rings and words is not None and self._answer_bell(words):
            return
        if self.busy:
            self._attend(math.inf if self._spoken else 0)
            if words is None or self._asking or self._purpose:
                return                          # it was nothing, or we have asked them something in the meantime
        if words == "":                         # only the name, so what they want comes now, spoken or typed
            if self.busy:
                self.control.pause()
                self._still.stop()
            self._open_field("steer" if self.busy else "task", "Change of plan?" if self.busy else "What should I do?",
                             keyboard=not self.system.full_screen_app(), since=self.ears.place)
        elif words is None or address.says_stop(words) and not self.busy and (self._cut_off or not (self.music or words.lower().startswith("stop"))):
            self._home_window = None            # nobody took the keyboard away, so nobody has to give it back
            self._dismissed()
        else:
            self._wish(words)

    def _overheard(self, words: str) -> None:
        """Something that turned out to be for us only once it was said."""
        if self._rings:                         # everything counts now, so most of it isn't for us
            if address.about_bell(words) is not None:
                self._answer_bell(words)
            return
        self._cut_off = self.mouth.speaking
        self.mouth.hush()
        if self._asking and not self._purpose:
            self._stop_listening()
            self._take_reply(address.reply(f"Sky, {words}", self._question.yes))
        elif self._purpose:
            self._spoken = True
            self._submitted(words)
        elif not self._listening:
            if not self.busy:
                self._home_window = self.system.front_window()
            self._wish(words)

    def _wish(self, words: str) -> None:
        """What somebody has said to us, without our name in it. A few things need no brain."""
        if self.staying and self._alone.isActive():
            self._alone.start()
        if (stay := address.keeps_listening(words, self.staying)) is not None:
            return self.stay(stay)
        if self.busy and address.says_stop(words):
            return self.stop()
        if self.busy and (wait := address.says_wait(words)) is not None:
            return self._wait(wait)
        self._purpose, self._spoken = "steer" if self.busy else "task", True
        self._submitted(words)

    def _deaf(self, why: str, cancel: threading.Event) -> None:
        if cancel is self._listening and self._asking and not self._purpose:
            self._stop_listening()              # then it takes a click
            log.info("ears: %s", why)
        elif cancel is self._listening:
            self._stop_listening()
            self._purpose = self._purpose or ("steer" if self.busy else "task")
            self._show(replace(self.pill.card, mood=Mood.IDLE, field="Type it instead"))
            log.info("ears: %s", why)
            self.pill.setToolTip(why)

    def offer_ears(self) -> None:
        """Voice needs one download; ask before fetching it."""
        self._purpose = ""
        self._stop_listening()
        try:
            self.ears = self.ears or self.system.ears(self.settings)
            size = self.ears.download_size()
            if self.ears.installed():
                return self._ears_ready()
            natural = self.mouth.natural
            size = f"Two downloads, {size} and {MEGABYTES} MB" if natural.possible and not natural.installed() else f"One download, {size}"
        except Exception as e:
            log.exception("voice is unavailable")
            return self.tell(Mood.ERROR, "Voice doesn't work on this PC", str(e)[:120], ("Okay", self.rest))
        spoken = TONGUES[self.settings.language].english
        self.tell(Mood.ASKING, "Want to talk to me?", f"{size}. Your voice stays on this PC.", ("Get it", self._grow_ears), ("Just typing", self._no_ears),
                  body="" if spoken == "English" else f"In {spoken}, that is. You can pick another language in the settings.")

    def learn(self, language: str) -> None:
        """Somebody wants to talk to us in another language. The one we have stays until the speech model for the new one is here."""
        wanted = replace(self.settings, language=language)
        other = self.system.ears(wanted)
        if not self.settings.ears or other.installed():
            self.apply(wanted)
            return
        self.tell(Mood.ASKING, f"Want me to learn {TONGUES[language].english}?", f"One download, {other.download_size()}.",
                  ("Get it", lambda: self._grow_ears(other, lambda: (self.apply(replace(self.settings, language=language)), self.tell(Mood.DONE, "Go ahead, try me", fade=4)))),
                  ("Never mind", self.rest))

    def _no_ears(self) -> None:
        self.rest()
        self._after_ears()

    def _grow_ears(self, ears=None, then=None) -> None:
        """Get the speech model, and a voice with it if this is the first time."""
        cancel, new = threading.Event(), ears or self.ears

        def show(done: float, what: str = "Growing ears", size: str = new.download_size().removeprefix("about ")) -> None:
            self._progress(what, done, size, cancel)
        show(0.0)
        last = [0.0]

        def progress(done: float, *what) -> None:
            if time.monotonic() - last[0] > .25:
                last[0] = time.monotonic()
                self.ui(lambda: show(max(done, .001), *what))

        def job() -> None:
            try:
                new.download(progress, cancel)
                if self.mouth.natural.possible and not then and not cancel.is_set():
                    try:
                        self.mouth.natural.download(lambda done: progress(done, "Learning to talk", f"{MEGABYTES} MB"), cancel)
                        self.settings.voice_offered = True
                    except Exception as e:      # then Windows' voices have to do, and it's offered again another day
                        log.warning("the voice didn't come: %s", e)
                if not cancel.is_set():
                    new.load()
                    self.ui(self._when_free, then or self._ears_ready)
            except Exception as e:
                log.warning("voice download failed: %s", e)
                why = str(e)[:120]
                if not cancel.is_set():
                    self.ui(self._when_free, lambda: self.tell(Mood.ERROR, "That download didn't work", why, ("Try again", lambda: self._grow_ears(ears, then)), ("Later", self.rest)))
        threading.Thread(target=job, name="download", daemon=True).start()

    def _ears_ready(self) -> None:
        self.settings.ears = True
        self.settings.save()
        self._tune_in()
        if getattr(self, "_first", False) and not self.settings.wake_offered:
            return self._ask_about_name()
        self._after_ears()

    # --- first run, and picking a brain ---

    def welcome(self) -> None:
        self._first = True
        self.tell(Mood.DONE, "Hey, I'm Sky", "I can work your PC for you", ("Set me up", self.choose_brain))

    def choose_brain(self) -> None:
        self.tell(Mood.ASKING, "Which brain should I use?", "Claude is the smartest. This PC is free and private.",
                  ("Claude", lambda: self._use_brain("claude")), ("API key", lambda: self._use_brain("key")), ("This PC", lambda: self._use_brain("local")))

    def _use_brain(self, which: str) -> None:
        if which != self.settings.brain:
            self.settings.brain, self.settings.brain_model = which, ""     # a model of one is unknown to the others
        self.settings.save()
        self.forget_brain()
        if which == "key" and not self.settings.key:
            return self._ask_for_key()
        self.check_brain()

    def _ask_for_key(self, why: str = "") -> None:
        """That belongs into the settings, where it can be pasted and nobody sees it."""
        self.open_settings("General")
        self.tell(Mood.ASKING, "Put your key into my settings", "Pick the service, paste the key, and then:", ("Look again", self.check_brain), ("Back", self.choose_brain), body=why)

    def check_brain(self) -> None:
        """See whether the chosen brain is there, and offer the one thing that's missing."""
        if window := getattr(self, "_settings_window", None):
            window.settle()                     # the key they have just pasted
        self.tell(Mood.THINKING, "Looking for my brain")

        def job() -> None:
            status = brain_status(self.settings)
            self.ui(self._brain_checked, status)
        threading.Thread(target=job, name="brain check", daemon=True).start()

    def _brain_checked(self, status) -> None:
        if status.ok:
            long = len(status.detail) > 90
            self.tell(Mood.DONE, f"Found it: {status.label}", "" if long else status.detail, ("Next", self._after_brain), body=status.detail if long else "")
        elif status.fix == "install":
            self.tell(Mood.ASKING, "I need Claude Code for that", "", ("Install it", self._install_claude), ("Back", self.choose_brain),
                      body="It's Anthropic's own program. Windows installs it with winget, which accepts Anthropic's and Microsoft's terms for you.")
        elif status.fix == "key":
            self._ask_for_key(status.detail)
        elif status.fix == "sign_in":
            self.tell(Mood.ASKING, "Claude Code isn't signed in", "", ("Open Claude Code", self._sign_in), ("Back", self.choose_brain),
                      body="Claude Code opens in its own window and takes you to Anthropic's sign-in page. I'm not part of that and never see your password.")
        else:
            self.tell(Mood.ERROR, "I can't find a local model", "", ("Look again", self.check_brain), ("Back", self.choose_brain), body=status.detail)

    def _install_claude(self) -> None:
        self._setup_step("Installing Claude Code", lambda line, cancel: self.system.install_claude(line, cancel), self.check_brain)

    def _sign_in(self) -> None:
        self._setup_step("Sign in to Claude Code", lambda _line, cancel: self.system.open_claude(self.settings, cancel), self.check_brain,
                         "I'll wait here")

    def _setup_step(self, title: str, work, then, note: str = "This can take a minute") -> None:
        cancel = threading.Event()
        back = ("Cancel", lambda: (cancel.set(), self.choose_brain()))
        self.tell(Mood.LOADING, title, note, back)

        def line(text: str) -> None:
            self.ui(lambda: cancel.is_set() or self.tell(Mood.LOADING, title, text[:90], back))

        def job() -> None:
            try:
                work(line, cancel)
                cancel.is_set() or self.ui(then)
            except Exception as e:
                log.warning("%s: %s", title, e)
                why = str(e)
                cancel.is_set() or self.ui(lambda: self.tell(Mood.ERROR, "That didn't work", "", ("Try again", then), ("Back", self.choose_brain), body=why))
        threading.Thread(target=job, name="setup", daemon=True).start()

    def _after_brain(self) -> None:
        if getattr(self, "_first", False) and not self.settings.ears:
            self.offer_ears()
        else:
            self._after_ears()

    def _after_ears(self) -> None:
        if getattr(self, "_first", False):
            self._first = False
            self.tell(Mood.DONE, f"All set. {'Say “Sky” or press' if self.settings.wake else 'Press'} {nice(self.settings.hotkey)}",
                      "Then talk or type. Esc stops me.", ("Got it", self.rest), ("What can you do?", lambda: (self.rest(), self.open_settings("What I can do"))))
        elif self.settings.ears and self.settings.wake_offered:
            self.tell(Mood.DONE, "I can hear you now", f"Press {nice(self.settings.hotkey)} and talk", fade=3)
        elif self.settings.ears:
            self.rest()
            self._offer()

    # --- the rest ---

    def open_settings(self, page: str = "") -> None:
        from .face.settings import SettingsWindow
        if not getattr(self, "_settings_window", None):
            self._settings_window = SettingsWindow(self)
        self._settings_window.present(page)

    def apply(self, new: Settings) -> str:
        """Use changed settings. Returns a complaint, or nothing."""
        old, complaint = self.settings, ""
        if new.hotkey != old.hotkey and not self.watcher.set_hotkey(new.hotkey):
            complaint, new.hotkey = f"Another program already uses {nice(new.hotkey)}.", old.hotkey
        elif new.hotkey != old.hotkey:
            self.hotkey_works = True
        if new.dictate_key != old.dictate_key and not self.watcher.set_hotkey(new.dictate_key, "dictate"):
            complaint, new.dictate_key = f"Another program already uses {nice(new.dictate_key)}.", old.dictate_key
        brain = [n for n in vars(new) if n.startswith(("brain", "claude")) or n in ("screenshots", "picture_side", "max_steps", "memory")]
        changed_brain = any(getattr(new, n) != getattr(old, n) for n in brain)
        changed_ears = (new.microphone, new.ears_model, new.language) != (old.microphone, old.ears_model, old.language)
        changed_voice, changed_stay = new.voice != old.voice, new.listen_on != old.listen_on
        look = {n: getattr(old, n) for n in vars(old) if n in ("hue", "vivid", "rest_as", "bar_as", "tray_as", "attached") or n.startswith("see_")}
        changed_wake = changed_ears or (new.ears, new.wake) != (old.ears, old.wake)
        for name, value in vars(new).items():
            setattr(old, name, value)           # everyone holds the same Settings object
        old.save()
        if changed_brain:
            self.forget_brain()
        if changed_ears:
            self.ears = None
        if changed_stay:
            self.staying = old.listen_on == "always" and old.ears
            self._alone.stop()
        if changed_wake or changed_stay:
            self._tune_in()
        if changed_voice:
            self.mouth.use(old.voice)
        self.mouth.speed, self.mouth.language = old.voice_speed, old.language
        if any(getattr(new, n) != look[n] for n in look):
            self._dress()
        self._apply_window_tricks()
        self._settle()
        self._look_around()
        return complaint

    def try_on(self, **changes) -> None:
        """What it would look like, while a slider moves. apply() makes it last."""
        for name, value in changes.items():
            setattr(self.settings, name, value)
        self._dress()

    def _dress(self) -> None:
        """Other colours, or another shape."""
        theme.dress(self.settings.hue, self.settings.vivid)
        self.pill.dress()
        self._wear()
        self.dressed.emit()

    def _make_rounds(self) -> None:
        """Every second and a half: stay out of games, stay on top."""
        self._look_around()
        if self._unheard:
            self._watch_for_somebody()
        idle = not self.busy and self.pill.card == Card()
        self._played = bool(self.music) and (self._played or self.music.pulse(time.perf_counter()).sure > .3)
        if self.music and idle and (self._song_is_over() or self._unseen > 40):
            self._bow()
        if idle and self.settings.hide_in_games and self.system.full_screen_app() and not (self.music and self._on_top):
            self._unseen += 1
            return self.pill.hide()
        self._unseen = 0
        self.pill.show()
        if QApplication.activePopupWidget() is None:        # our own menu is open
            winlook.keep_on_top(self.pill)

    def _look_around(self) -> None:
        """What day it is, whether to go easy, and whether there is a new version."""
        if self.settings.updates and not 0 <= time.time() - self.settings.updates_looked < 86400 and self.can_update():
            self.look_for_updates()
        self.hat = hats.hat_for(date.today()) if self.settings.dress_up else ""
        if self.hat != self.pill.hat:
            self.pill.wear_hat(self.hat)
        self.pill.easy, self.pill.calm = winlook.on_battery(), not winlook.likes_motion()
        if self.backdrop:
            self.backdrop.easy = self.pill.easy

    def quit(self) -> None:
        self.stop()
        self.dictation and self.dictation.stop()
        self._sound(False)
        self._stop_listening()
        self.wake and self.wake.close()
        self._warming and self._warming.set()
        self.watcher.close()
        self.mouth.close()
        self.forget_brain()
        self._jobs.put(None)
        self._worker.join(4)
        if self.backdrop:
            self.backdrop.close()
        QApplication.instance().quit()


def clip(text: str) -> str:
    """The start of what somebody said, for the card."""
    return text if len(text) <= 70 else text[:69].rstrip() + "…"


def nice(combo: str) -> str:
    """ "ctrl+alt+b" as people write it."""
    return "+".join(part.capitalize() if len(part) > 1 else part.upper() for part in combo.split("+"))


class RealSystem:
    """Everything app.py needs from Windows. Tests bring their own."""

    def desktop(self, control, settings, cover):
        from .hands.desktop import WindowsDesktop
        return WindowsDesktop(control, settings, cover)

    def watcher(self, on_summon, on_user, desktop):
        from .hands.watcher import Watcher
        return Watcher(on_summon, on_user, desktop)

    def mouth(self, voice):
        from .voice.mouth import Mouth
        return Mouth(voice)

    def ears(self, settings):
        from .voice.ears import Ears
        return Ears(settings.ears_model, settings.microphone, HOME / "models", settings.language)

    def wake(self, *what):
        from .voice.wake import Wake
        return Wake(*what)

    def music(self):
        from .voice.music import Music
        return Music()

    def chime(self, on: bool) -> None:
        from .voice.chime import ring
        ring(on)

    def wake_at(self, when: float) -> None:
        from .hands.awake import wake_at
        wake_at(when)

    def stay_awake(self) -> None:
        from .hands.awake import stay_awake
        stay_awake()

    def front_window(self):
        from .hands.windows import front_window
        return front_window()

    def focus(self, handle: int) -> bool:
        from .hands.windows import focus
        return focus(handle)

    def updates(self) -> bool:
        return updates.possible()

    def language(self) -> str:
        from .voice.tongues import of_windows
        return of_windows()

    def clipboard(self) -> str:
        from .hands.clipboard import get_text
        return get_text()

    def idle_for(self) -> float:
        from .hands.windows import idle_for
        return idle_for()

    def full_screen_app(self) -> bool:
        from .hands.windows import full_screen_app
        return full_screen_app()

    def playing(self) -> bool:
        from .hands.windows import playing
        return playing()

    def install_claude(self, on_line, cancel) -> None:
        from .claude_setup import install
        install(on_line, cancel)

    def open_claude(self, settings, cancel) -> bool:
        from .brain.claude import find_claude
        from .claude_setup import open_claude_code
        return open_claude_code(find_claude(settings), cancel)
