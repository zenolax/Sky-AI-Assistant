"""The loop: look, think, ask the judge, act, look again. One Agent lives as long as the program.

Everything that can happen in the middle of that is dealt with here: the user stops it, takes the mouse,
changes the plan or says no, a window disappears, the model talks nonsense. run() never raises; whatever
happens, what comes back is an Outcome.
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

from ..contracts import (FINGERPRINT_SIZE, Approval, BrainError, Desktop, DesktopError, Element, Facts, Interrupted, Listener,
                         Mood, Outcome, Rect, Screen, Stopped, changed, plain, says)
from .. import memory, reminders, routines
from . import backstage, lines, prompts, sites, worth
from .actions import (CHECK, GRID, Action, Answer, Arrange, Ask, BadAnswer, Click, ClickAt, Done, Drag, File, Forget, Forgotten, GiveUp,
                      Hiccup, Ignore, Invalid, Key, Look, Note, OpenApp, OpenUrl, Read, Remember, Remind, Run, Scroll, Set, SwitchWindow, TooMuch,
                      Type, Wait, app_name, clean, describe, find_object, plain_text, plainly, record, role_of, schema, to_action, validate)
from .commands import only_opens
from .judge import is_field, judge
from .reflex import asks, memorable, reflex
from .told import Told

if TYPE_CHECKING:
    from ..config import Settings
    from ..control import Control
    from . import Brain

log = logging.getLogger("sky.agent")

PAGE_LOADS = 8.0        # seconds a web page gets to show its text
MARKED = 12_000         # characters of what the user has selected that go along with a task about it
FEW = 8                 # with fewer things to click than this, a local model gets a picture as well
CORRECTIONS = 2         # how often a useless answer may be repaired before the step counts as failed
FAILURES = 4            # failed steps in a row before it gives up
SAME = 3                # the same action without any effect before it is told that it's stuck
CHECKS = 2              # how often a local model that says "done" is sent back to look again
BLOCKED = 120.0         # seconds to wait for the user to deal with an administrator prompt or the lock screen
TOKENS, MORE_TOKENS = 1500, 5000
AHEAD = 20              # actions in one answer of a brain that plans ahead; it is told 10, unless it draws
STILL = 0.4             # seconds the user's hands have to be off the mouse and the keyboard before we reach for them
GAP = 2.0               # seconds we wait for that when they want us to go on anyway
LOADING = 8.0           # as long may a program take to show what is in its window
HEAVY = 7000            # a conversation of this many tokens isn't worth dragging into the next task
DRAWN = 0.16            # with this much of a window full of something nobody can name, a picture is sent along
MOST_SCROLLS = 80
AGAIN = 2               # as often may the same text go into the same box
PAGE = 12_000           # characters of a page handed over at once

Ending = tuple[str, str]        # status and text of an Outcome
# "Translate this", "what does that mean": then what they have selected on the screen may be what they mean.
_MARKED = re.compile(r"""\b(?:select(?:ed|ion)|highlighted|marked)\b
    | \b(?:translate|rewrite|rephrase|reword|summari[sz]e|sum\ up|explain|shorten|improve|proofread|correct|fix|simplify|expand|reply|respond|answer|define|look\ up|google|search|spell|check|polish|clean\ up
        |make|turn|convert|format|what|who|where|is|are|how|say|save|write|put|send|copy|remember|add|read|calculate|solve|count|compare|tell)\b.{0,40}
      \b(?:this|these|those|that(?!\ (?:i|i['’]\w+|you|you['’]\w+|he|she|it|we|they|(?:he|she|it|we|they|there)['’]\w+|there|the|an?|my|your|his|her|our|their|this|these|those|every\w*|no\w*|all|some\w*|if|when
        |(?-i:[A-Z])[\w'’]*)\b))\b(?!\ (?:window|app|program|file|folder|song|video|tab|page|site|website|computer|pc|game|screen|time|week|month|year|morning|evening|afternoon|day)\b)
    | \b(?:translate|rewrite|rephrase|reword|summari[sz]e|sum|explain|shorten|proofread|correct|simplify|expand|define|polish)\ (?:it|them)\b
    | \bmake\ (?:it|them)\ (?:\w+\ ){0,2}(?:short|long|simpl|formal|friendl|polite|professional|clear|concise|nice|casual|funn|kind|warm|better|sound|plain|brief)\w*""", re.I | re.X)
_EASY = (Click, ClickAt, Key, Type, Scroll, OpenApp, OpenUrl, SwitchWindow, Set, Arrange, File)     # everybody can see what comes of these
_TELLING = re.compile(r"\b(?:\w+n['’]t|can ?not|not|no|already|but|however|instead|only|except|unless|failed|error|first|sorry|you (?:have|need|should|may))\b|\?", re.I)


class Agent:
    """Carries out one task at a time, on the thread that calls run(). The attributes may be replaced between tasks."""

    def __init__(self, desktop: Desktop, brain: Brain, control: Control, listener: Listener, settings: Settings) -> None:
        self.desktop, self.brain, self.control, self.listener, self.settings = desktop, brain, control, listener, settings
        self.past: deque[tuple[str, str]] = deque(maxlen=3)     # tasks and how they ended, so "make it bold" makes sense
        self.told = Told()          # what a brain that remembers knows about the screen

    def run(self, task: str, heard: bool = False, given: str = "") -> Outcome:
        """Do a task. Blocks until it is over and never raises. heard: it was spoken, and may not have been for us. given: files or a text
        that came with it."""
        began, job, ours = time.monotonic(), None, not self.control.running
        worth.speaks(self.settings.language)
        spent = getattr(self.brain, "spent", 0)
        if ours:                    # otherwise the user may have said something already, and that counts
            self.control.begin()
        try:
            job = _Job(self, plain_text(task).strip(), heard, given)
            status, text = job.work()
        except (Interrupted, Stopped):
            status, text = "stopped", "Stopped."
        except (BrainError, DesktopError) as problem:
            status, text = "failed", str(problem)
        except Exception as error:
            log.error("a task ended with %s", type(error).__name__)
            log.debug("details", exc_info=True)
            status, text = "failed", "Something went wrong inside me, so I stopped. What I did so far stays as it is."
        finally:
            if ours:
                self.control.end()
        outcome = Outcome(status, text, job.steps if job else 0, round(time.monotonic() - began, 1),
                          max(getattr(self.brain, "spent", 0) - spent, 0), job.thoughts if job else 0,
                          bool(job and status == "done" and job.small(text, time.monotonic() - began)))
        log.info("%s after %d steps in %.0f s, %d tokens", status, outcome.steps, outcome.seconds, outcome.tokens)
        if job and job.story.task and status != "ignored":
            self.past.append((clean(job.story.task, 300), f"{status}: {clean(text, 300)}"))
            with suppress(Interrupted, Stopped):
                job.say({"done": Mood.DONE, "stopped": Mood.IDLE}.get(status, Mood.ERROR), text)
        return outcome


class _Deed(NamedTuple):
    """Something that was just done and waits for the next look to show what came of it."""
    what: str
    key: tuple[Any, ...] | None = None      # tells whether two actions are the same; None for a remark
    sure: str | None = ""                   # what to say when nothing on the screen changed, if that is fine; None = only waited


class _Coming:
    """An answer that is still being written. Its actions come out one by one, as soon as each one is complete."""

    sure, plan = False, ()

    def __init__(self, ask: Callable[[], Iterator[str]], check: Callable[[dict[str, Any], str], Action],
                 whole: Callable[[dict[str, Any]], Answer]) -> None:
        self._ask, self._check, self._whole = ask, check, whole
        self._pieces: Iterator[str] = iter(())
        self._lines = lines.Lines()
        self.actions: list[Action] = []
        self.dropped = 0

    def begin(self) -> "_Coming | Answer":
        """Wait for the first action. Raises Invalid when it makes no sense, and BadAnswer when there is none at all."""
        self.close()
        self._pieces, self._lines, self.actions = self._ask(), lines.Lines(), []
        while not self._lines.text.strip() and self._read():
            pass
        if self._lines.text.lstrip().startswith(("{", "```json")):      # old habits
            while self._read():
                pass
            if found := find_object(self._lines.text):
                self.close()
                return self._whole(found)
        if not self._more():
            raise BadAnswer(self._lines.text)
        return self

    def __iter__(self) -> Iterator[Action]:
        n = 0
        while n < len(self.actions) or self._more():
            yield self.actions[n]
            n += 1

    def close(self) -> None:
        """Enough heard."""
        self._pieces.close() if hasattr(self._pieces, "close") else None

    def _read(self) -> bool:
        piece = next(self._pieces, None)
        if not piece:                               # "" says that this was all of it
            self._lines.ended = True
            return False
        self._lines.feed(piece)
        return True

    def _more(self) -> bool:
        """Wait for the next action. False when there is none."""
        if self.actions and self.actions[-1].alone:
            return False
        while True:
            command = self._lines.next()
            if command is None:
                if self._lines.ended:
                    return False
                self._read()
            elif command.verb not in lines.VERBS and re.match(r"[A-Z*\"']|\S+(?:\s+\S+){2,}.*[.!?:,]$", command.line, re.S):
                continue                            # it says something first
            elif len(self.actions) >= AHEAD:
                self.dropped += 1
                return False
            else:
                self.actions.append(self._check(lines.item(command), command.thought))
                return True


class _LookAgain(Exception):
    """The rest of this answer is off. The message tells the model why. A problem, in words for the user, makes
    it a failed step."""

    def __init__(self, why: str = "", problem: str = "") -> None:
        super().__init__(why)
        self.problem = problem


class _Job:
    """One task, from the first look to the end."""

    def __init__(self, agent: Agent, task: str, heard: bool = False, given: str = "") -> None:
        self.desktop, self.brain, self.control = agent.desktop, agent.brain, agent.control
        self.listener, self.settings = agent.listener, agent.settings
        self.story, self.told = prompts.Story(task, tuple(agent.past), heard=heard and agent.brain.remembers, given=given[:MARKED]), agent.told
        self.story.when = f"{datetime.now():%A %Y-%m-%d %H:%M}"
        if self.settings.memory:
            self.story.memory = tuple(memory.lines())
        self.fresh = False                      # the next message starts a new conversation
        self.by_eye = False                     # the last answer pointed at the picture
        self.ready: Answer | None = None        # an answer that didn't take a brain
        if self.brain.remembers:
            if getattr(self.brain, "size", 0) > HEAVY:
                self.brain.forget()
            if self.brain.fresh:
                self.told.forget(numbers=True)
            elif agent.past and not agent.past[-1][1].startswith("done"):
                self.story.add(f"The task before this one ended early: {agent.past[-1][1]}")
        self.steps = self.thoughts = 0          # looks at the screen, and how often the brain was asked
        self.did: list[Action] = []             # everything that was carried out
        self.plain = True                       # nobody was asked anything, and nothing was read
        self.screen: Screen | None = None       # the last thing we saw
        self.deeds: list[_Deed] = []
        self.last: tuple[Action, Element | None, tuple[int, int] | None, Screen] | None = None      # what we did last, and where
        self.touched = False                    # whether the answer in hand used the mouse, the keyboard or a window
        self.stirred = False                    # whether it moved a window
        self.tries: Counter[tuple[Any, ...]] = Counter()    # what was tried since the screen last changed
        self.typed: Counter[tuple[Any, ...]] = Counter()    # and what was typed where, ever
        self.quiet = 0                          # answers in a row that changed nothing
        self.failed, self.problem = 0, ""
        self.declined: set[Approval] = set()
        self.nudged = False                     # whether we have told it already to open things the direct way
        self.planned = self.acted = self.curious = False
        self.checks = 0
        self.limit = prompts.CONTROLS
        if hasattr(self.brain, "on_look"):
            self.brain.on_look, self.brain.may_read = self._looks_up, self._may_read

    def _looks_up(self, what: str, page: bool) -> None:
        """The brain does that by itself, and it takes a few seconds."""
        self.plain = False
        self.say(Mood.THINKING, f"Reading {clean(sites.site_of(what).removeprefix('www.'), 40) or 'a page'}" if page else f'Looking up "{clean(what, 60)}"')

    def _may_read(self, url: str) -> str:
        """Why the brain may not read this page on the web, or "". Nobody gets to see these addresses, so they must not carry anything along."""
        why = "It is no page on the web." if sites.at_home(url) else backstage.numbers_in(url) or sites.doubts(url, self.story.words, True)
        return why and f"Not read. {why} Search for it, or open it with go if the user wants to see it; then they get asked."

    def work(self) -> Ending:
        if not self.story.task:
            return "failed", "I didn't catch that. What should I do?"
        if self.story.given:
            pass                                                        # "open this": no plain wish after all
        elif routine := routines.find(self.story.task):                 # their own words for it come first
            if said := self._unfold(routine):
                return "done", said
        elif wish := routines.understand(self.story.task):
            return "done", routines.carry_out(wish)
        elif not (self.settings.memory and memory.means_something(self.story.task)):
            if wish := reminders.understand(self.story.task):
                return "done", reminders.carry_out(wish)
            self.ready = reflex(self.story.task, self.desktop.has_app)
        if self.settings.memory and not self.brain.remembers and not self.story.given:      # a small model isn't told how to do this itself
            self.ready = self.ready or memorable(self.story.task)
        if self.ready and len(self.ready.actions) == 1 and isinstance(self.ready.actions[0], Done):
            return "done", self.ready.actions[0].summary        # nothing to do, only something to say
        if not self.story.given and _MARKED.search(self.story.task):
            self.story.selected = self._selected()
        while True:
            try:
                ending = self._step()
            except Interrupted:
                self._wait_for_user()
                continue
            if ending:
                return ending

    def _unfold(self, routine: "routines.Routine") -> str:
        """One phrase, several things. What needs no thinking comes first, up to the first step that does. When there is nothing left to
        do but to say something, that comes back."""
        actions, said, left = [], [], list(routine.steps)
        while left:
            if wish := reminders.understand(left[0]):
                said.append(reminders.carry_out(wish))
            elif answer := reflex(left[0], self.desktop.has_app):
                does = [action for action in answer.actions if not isinstance(action, Done)]
                actions += does
                said += [] if does else [answer.actions[-1].summary]
            else:
                break
            left.pop(0)
        if left:
            already = [*said, *(describe(action) for action in actions)]
            self.story.task = f'"{routine.phrase}", which stands for: {"; ".join(left)}'
            if already:
                self.story.add(f"The steps before these are done or under way: {'; '.join(already)}")
        elif actions:
            actions.append(Done(" ".join(said) or f"{routine.phrase[:1].upper()}{routine.phrase[1:]}."))
        else:
            return " ".join(said)
        self.ready = Answer(tuple(actions), sure=not left) if actions else None
        return ""

    def _selected(self) -> str:
        """What they mean by "this", if they have marked it."""
        try:
            found = self.desktop.selected(copy=True).strip()
        except DesktopError as error:
            log.info("can't tell what is selected: %s", error)
            return ""
        return found if len(found) <= MARKED else f"{found[:MARKED]}\n(It goes on for {len(found) - MARKED} more characters. key ctrl+c and set clipboard work with all of it.)"

    def small(self, text: str, seconds: float) -> bool:
        """Whether that was nothing to talk about: a window opened, the music went on, and everybody can see or hear it."""
        return (self.plain and 0 < len(self.did) <= 8 and seconds < 15 and not asks(self.story.task) and not self.story.added
                and all(isinstance(a, _EASY) and not (isinstance(a, Type) and (a.enter or len(a.text) > 80)) and not (isinstance(a, File) and a.how != "open")
                        for a in self.did)
                and len(text) <= 90 and not _TELLING.search(text))

    def _step(self) -> Ending | None:
        """One look, one answer, and whatever it says to do."""
        if self.failed >= FAILURES:
            return "failed", f"I got stuck, so I stopped. {self.problem}"
        if self.steps >= self.settings.max_steps:
            return "failed", f"I've taken {self.steps} steps and I'm still not done, so I stopped. Say \"keep going\" and I will."
        began = time.monotonic()
        screen, picture = self._look()
        self._listen()
        seen = time.monotonic()
        self.thoughts += self.ready is None
        answer, self.ready = self.ready or self._think(screen, picture), None
        self.steps += 1
        log.info("step %d: looked %.1f s, %d controls%s, thought %.1f s, chose %s", self.steps, seen - began,
                 len(screen.elements), " and a picture" if picture else "", time.monotonic() - seen,
                 ", ".join(a.action for a in answer.actions) if answer else "nothing useful")
        if answer is None:
            self._listen() or self._fail("My brain kept giving answers I can't use.")
            return None
        self.story.plan = self.story.plan or answer.plan
        try:
            return None if self._listen() else self._carry_out(answer, screen)      # unless the plan just changed
        finally:
            if isinstance(answer, _Coming):
                answer.close()
                log.info("step %d: did %s", self.steps, ", ".join(a.action for a in answer.actions))

    def _carry_out(self, answer: "Answer | _Coming", screen: Screen) -> Ending | None:
        """Do what an answer says, one after the other. While it is still being written, the first part is done already."""
        waiting = isinstance(answer, _Coming)
        ready = () if waiting else tuple(answer.actions)
        before = [self._at(spot) if n and spot else None for n, spot in enumerate(self._spot(a, screen) for a in ready)]
        known = {_front(screen), *(w.handle for w in screen.windows)}       # windows that are no surprise
        self.by_eye = any(isinstance(action, (ClickAt, Drag)) for action in ready)
        self.touched = self.stirred = learned = False
        patience, n, actions = 1.5, 0, iter(answer if waiting else ready)
        while True:
            try:
                action = next(actions, None)
                if action is None:
                    break
                if n and self.control.waiting:
                    self.deeds.append(_Deed("The rest of your answer was left out, because the user said something."))
                    break
                self.by_eye = self.by_eye or isinstance(action, (ClickAt, Drag))
                if n and isinstance(action, Done):
                    if learned:
                        self.story.add("Your done was left out, because you couldn't know yet what comes now.")
                        break
                    return ("done", action.summary) if answer.sure or not self.touched else self._done_ahead(action, known, patience)
                if action.direct:
                    learned = self._direct(action, screen) or learned
                    continue
                if self.touched:
                    self._rest(0.9)         # 0.6 when nothing came of it, less when something did
                there, spot, was, later = screen, self._spot(action, screen), _UNKNOWN if waiting else before[n], n > 0
                if getattr(action, "window", "") or getattr(action, "name", "") and isinstance(action, (Click, Type)):
                    there, was, later = self._arrive(action, 8.0 if patience > 1.5 else 3.0), None, False
                    known.add(_front(there))
                    action = _numbered(action, there)
                    spot = self._spot(action, there)
                ending = self._do(action, there, spot, was, later)
                if isinstance(action, _BRINGS):
                    known.add(self.desktop.front_handle())
                    patience = max(patience, 4.0 if not isinstance(action, SwitchWindow) else 1.5)
                learned = learned or action.tells
            except _LookAgain as stop:
                if str(stop):
                    self.deeds.append(_Deed(str(stop)))
                if stop.problem:
                    self._fail(stop.problem)
                break
            except Invalid as wrong:        # a later line of an answer that was still coming in
                self.deeds.append(_Deed(f"The rest of your answer was left out. {wrong}"))
                break
            except (Hiccup, BadAnswer) as error:        # the brain dropped out halfway; what it said so far is done
                log.info("the rest of the answer never came: %s", type(error).__name__)
                break
            finally:
                n += 1
            if ending:
                return ending
            self.failed = 0
        if answer.dropped:
            self.deeds.append(_Deed(f"Only the first {len(answer.actions)} actions of your answer were done. " + (
                "More at once is too many." if len(answer.actions) >= AHEAD else "The rest came after something you have to see first.")))
        if any(deed.key for deed in self.deeds):
            self._rest(patience)
        elif self.stirred:
            self._settle(0.6)
        return None

    def _fail(self, problem: str) -> None:
        self.failed, self.problem = self.failed + 1, problem

    # --- the user ---

    def say(self, mood: Mood, text: str) -> None:
        try:
            self.listener.on_mood(mood, text)
        except (Interrupted, Stopped):
            raise
        except Exception as error:      # a hitch in the looks is no reason to stop working
            log.error("the face couldn't show a mood: %s", type(error).__name__)

    def _listen(self) -> bool:
        """Take in what the user said in the meantime. Newer words win, and everything gets a new chance."""
        said = [words for words in (plain_text(w).strip() for w in self.control.take_steering()) if words]
        for words in said:
            self._write_down()
            self.story.hear(words)
        if said:
            self.failed = self.quiet = self.checks = 0
            self.tries.clear()
            self.typed.clear()
            self.declined.clear()
        return bool(said)

    def _wait_for_user(self) -> None:
        """The user stopped or paused. Comes back when it is our turn again."""
        if self.control.stopped:
            raise Stopped
        log.info("paused")
        self.say(Mood.PAUSED, "Paused, it's all yours")
        self.control.wait_while_paused()
        self._write_down()
        self.story.add("The user took over for a moment. The screen may be different now.")
        log.info("carrying on")

    def _ask_user(self, question: str) -> None:
        self.plain = False
        self._write_down()
        self.say(Mood.ASKING, question)
        reply = plain_text(self.listener.ask(question) or "").strip()
        if reply:
            self.story.answers.append(reply)
        self.story.add(f'You asked: "{question}" The user answered: {reply or "(nothing)"}', keep=True)

    def _permission(self, approval: Approval, what: str) -> None:
        """Get a yes, or don't come back."""
        if approval in self.declined:
            raise _LookAgain(f"{what}: not done, the user already said no to this. Do something else or give up.",
                             "You said no to something I couldn't do without.")
        log.info("asking the user first (%s)", approval.kind)
        self.plain = False
        self.say(Mood.ASKING, approval.title)
        try:
            yes = self.listener.approve(approval) is True       # anything else is a no
        except (Interrupted, Stopped):
            raise
        except Exception as error:
            log.error("couldn't ask the user: %s", type(error).__name__)
            yes = False
        self.control.check()
        if not yes and self._listen():
            raise _LookAgain(f'{what}: not done. When asked "{approval.title}" the user said that instead of yes. If it has nothing to do with it, '
                             "they were talking to somebody else; then do this step again.")
        if not yes:
            self.declined.add(approval)
            raise _LookAgain(f"{what}: not done, the user said no. Do not do this, and do not look for another way to get the "
                             "same result. Go on without it, or ask what they want instead.",
                             "You said no to something I couldn't do without.")

    # --- looking ---

    @property
    def _sees(self) -> bool:
        return self.brain.can_see and self.settings.screenshots != "never"

    def _wants_picture(self, screen: Screen | None) -> bool:
        """Pictures cost time and tokens. One is worth it when the list of controls doesn't tell enough."""
        ahead = self.brain.remembers
        if not self._sees:
            return False
        if self.settings.screenshots == "always" or self.curious or self.by_eye or self.quiet >= (1 if ahead else 2):
            return True
        if ahead and not self.steps and _ABOUT_SEEING.search(self.story.task):
            return True
        return screen is not None and (not screen.elements_ok or sum(e.clickable for e in screen.elements) < FEW
                                       or ahead and _drawn(screen))

    def _look(self, closely: bool = False) -> tuple[Screen, bool]:
        """The screen as it is now, and whether the brain gets the picture of it as well."""
        self.fresh = self.brain.remembers and self.brain.fresh
        screen = self._see(closely or self._wants_picture(self.screen), whole=self.curious)
        self._report(screen)
        if screen.jpeg is None and (closely or self._wants_picture(screen)):
            screen = self._see(True)
        picture = screen.jpeg is not None and (closely or self._wants_picture(screen))
        self.screen, self.curious = screen, False
        return screen, picture and self._sees

    def _see(self, picture: bool, whole: bool = False) -> Screen:
        """Look, and wait if something is on the screen that no program can touch."""
        tries, since = 0, 0.0
        while True:
            self.control.check()
            try:
                screen = self.desktop.look(picture and self._sees, whole)
            except DesktopError:
                tries += 1
                if tries == 3:
                    raise
                self.control.sleep(0.5)
                continue
            now = time.monotonic()
            if not screen.blocked:
                if since:
                    self.deeds.append(_Deed("(Windows showed something only the user can deal with. It is gone now.)"))
                return self.told.number(screen) if self.brain.remembers else screen
            since = since or now
            if now - since > BLOCKED:
                raise DesktopError(f"{screen.blocked.rstrip('.')}. I waited two minutes, then I stopped.")
            self.say(Mood.PAUSED, screen.blocked)
            self.control.sleep(1.0)

    def _report(self, screen: Screen) -> None:
        """Now that we see the screen again: what did the last actions do?"""
        done = [deed for deed in self.deeds if deed.key]
        if done and self.screen:
            if _differs(self.screen, screen):
                self.quiet = 0
                self.tries.clear()
                front = screen.window.title if screen.window else "the desktop"
                came_of_it = f'now in front: "{clean(front, 80)}"' if _front(self.screen) != _front(screen) else "the screen changed"
            elif (certain := [deed.sure for deed in done if deed.sure is not None]) and all(certain):
                came_of_it = certain[-1]
            else:
                self.quiet += 1
                self.tries.update(deed.key for deed in done)
                most = max(self.tries[deed.key] for deed in done)
                came_of_it = "nothing visible changed" + (
                    f". You have done exactly this {most} times now without any effect. You are stuck, so do something different."
                    if most >= SAME else "")
            last = max(n for n, deed in enumerate(self.deeds) if deed.key)
            self.deeds[last] = _Deed(f"{self.deeds[last].what}: {came_of_it}")
        self._write_down()

    def _write_down(self) -> None:
        for deed in self.deeds:
            self.story.add(deed.what)
        self.deeds.clear()

    def _settle(self, patience: float, least: float = 0.2, beside: Rect | None = None) -> None:
        try:
            self.desktop.settle(patience, least, beside)
        except DesktopError:
            pass

    def _rest(self, patience: float) -> None:
        """Wait until the last action has had its effect. Some things show at once. A link or Enter in a web page takes
        a moment, and until then the old page looks as if it were the answer."""
        if self.last is None:
            return self._settle(patience)
        action, element, spot, screen = self.last
        role, page = role_of(element), any(role_of(e) == "document" for e in screen.elements)
        enters = (isinstance(action, Key) and action.keys.endswith("enter")
                  or isinstance(action, Type) and (action.enter or action.text.endswith("\n")))
        if isinstance(action, Type) and not enters or isinstance(action, Click) and action.kind == "left" and (
                role == "edit" or role in ("checkbox", "radiobutton") and not page):
            return self._settle(0.3)
        beside = None
        if isinstance(action, (Click, ClickAt)) and spot:
            beside = element.rect if element else Rect(spot[0] - 40, spot[1] - 20, spot[0] + 40, spot[1] + 20)
        if isinstance(action, _BRINGS):
            self._settle(patience, 0.8 if isinstance(action, OpenUrl) else 0.2)
            return self._until_loaded()
        if page and (enters or role == "link"):
            return self._settle(min(patience * 5 / 3, 4.0), 0.8, beside)
        self._settle(patience, beside=beside)

    def _until_loaded(self) -> None:
        """A program that just started shows its title bar first and what is in it a second or two later. Asking the
        brain about an empty window only gets the answer that it has to wait."""
        before = -1
        for n in range(round(LOADING / 0.2)):
            now = self._see(False)
            strip = min(80, now.window.rect.height // 4) + now.window.rect.top if now.window else 0
            inside = sum(e.rect.bottom > strip for e in now.elements)
            blank = not inside and len(set(now.fingerprint)) < 12       # one colour, perhaps with a logo on it
            if inside == before and (inside >= 3 or n >= 8 and not blank):
                return                          # all there, or one of those that list next to nothing
            before = inside
            self.control.sleep(0.2)

    # --- thinking ---

    def _think(self, screen: Screen, picture: bool) -> Answer | None:
        """Ask the brain what to do, and have it repair an answer that can't be used. None if that leads nowhere."""
        asleep = not self.planned and not getattr(getattr(self.brain, "info", None), "loaded", True)
        self.say(*(Mood.LOADING, "Waking up my brain") if asleep else (Mood.THINKING, "Thinking"))
        frame = prompts.picture_size(screen.jpeg if picture else None, screen.area,
                                     self.settings.picture_side) if self.brain.pixels else GRID
        most, tokens, attempts, speech, lost = AHEAD if self.brain.batches else 1, TOKENS, 0, "", 0
        before = self.story.told, self.story.reading
        messages = self._question(screen, picture, frame)
        coming: _Coming | None = None
        while attempts <= CORRECTIONS:
            shape = schema(not self.planned, self._sees, picture, most)
            raw: Any = {}
            try:
                if getattr(self.brain, "streams", False):
                    coming = _Coming(lambda asked=messages: self.brain.stream(asked, self.control.interrupted),
                                     lambda one, thought: to_action(one, thought, screen, self._sees, picture, frame, True),
                                     lambda raw: validate(raw, screen, can_see=self._sees, has_picture=picture, frame=frame, most=most))
                    answer = self._once_more(coming.begin)
                else:
                    raw = self._once_more(lambda: self.brain.answer(messages, shape, self.control.interrupted, tokens))
                    answer = validate(raw, screen, can_see=self._sees, has_picture=picture, frame=frame, most=most)
                self.planned = True
                return answer
            except (Interrupted, Forgotten) as gone:        # nobody knows how much of the question it still saw
                self.told.forget()
                self.story.told, self.story.reading = before
                lost += 1
                if isinstance(gone, Interrupted) or lost > 3:
                    raise
                self.fresh, messages = True, self._question(screen, picture, frame)
                continue
            except TooMuch:
                if self.limit < 40:
                    raise
                self.limit, picture = self.limit // 2, False        # a shorter list from now on
                messages = self._question(screen, picture, frame)
                continue
            except BadAnswer as bad:
                if coming and not bad.cut_off and asks(self.story.task) and (answer := _in_so_many_words(bad.text)):
                    self.planned = True
                    return Answer((Done(answer),))          # they wanted to know something, and here it is
                said, kind = bad.text, "no command"
                speech, problem = said, "There was no command in it." if coming else "There was no JSON object in it."
                if bad.cut_off:
                    kind, problem, tokens = "cut off", "It was too long and got cut off. Keep the thought to one short sentence.", MORE_TOKENS
            except Invalid as wrong:
                said, speech, problem, kind = json.dumps(raw, ensure_ascii=False), "", str(wrong), "a command that makes no sense"
                if coming:
                    coming.close()
            attempts += 1
            log.info("the answer was no use, attempt %d: %s", attempts, kind)      # and not a word of what was in it
            messages = prompts.correct([] if self.brain.remembers else messages, said, problem)
        if self.brain.remembers and speech.strip():     # it insists on talking, so it has something to say to the user
            return Answer((GiveUp(clean(speech, 600)),))
        self.story.add("Your last answers could not be used, so nothing was done.")
        return None

    def _question(self, screen: Screen, picture: bool, frame: tuple[int, int]) -> list[prompts.Message]:
        if not self.brain.remembers:
            return prompts.compose(self.story, screen, picture, frame, first=not self.planned, can_see=self._sees, limit=self.limit)
        if self.fresh:
            self.told.forget()
        messages = prompts.tell(self.story, self.told.scene(screen, frame, picture), screen.jpeg if picture else None, self.fresh)
        self.story.told, self.story.reading, self.fresh = len(self.story.lines), "", False
        return messages

    def _once_more(self, ask: Callable[[], Any]) -> Any:
        try:
            return ask()
        except Hiccup:
            log.info("the brain dropped out, asking once more")
            self.control.sleep(1.0)
            return ask()

    # --- acting ---

    def _do(self, action: Action, screen: Screen, spot: tuple[int, int] | None, was: Element | None,
            later: bool) -> Ending | None:
        element = screen.element(action.id) if getattr(action, "id", 0) else None
        what, key = record(action, element), _sameness(action, element)
        if isinstance(action, Done):
            return self._finish(action)
        if isinstance(action, GiveUp):
            return "failed", action.reason
        if isinstance(action, Ignore):
            if self.story.heard and not self.acted:
                return "ignored", ""
            raise _LookAgain("ignore: not possible, the user typed this or it was begun already. Do it, ask, or fail.")
        if isinstance(action, Ask):
            self._ask_user(action.question)
            return None
        if self.tries[key] >= SAME:
            self._ask_user(f"I'm stuck. I tried this {SAME} times and nothing happened: {what}. What should I do?")
            self.tries.clear()
            raise _LookAgain
        if isinstance(action, Type) and len(action.text) > 3 and not action.clear:
            self.typed[key] += 1
            if self.typed[key] > AGAIN:             # whatever it is after, more of the same won't do it
                self.curious = self._sees
                raise _LookAgain(f"{what}: not done, because you have typed exactly this there {AGAIN} times already. "
                                 "Look at what is there now.")
        if isinstance(action, (Look, Note)):
            self.tries[key] += 1
            self.curious = isinstance(action, Look)
            self.story.add("asked for a picture" if self.curious else f"note: {action.text}", keep=not self.curious)
            return None
        if isinstance(action, Read):
            self._read(action, screen)
            return None
        if isinstance(action, (Remember, Forget)):
            self._remember(action, what)
            return None
        if isinstance(action, Remind):
            self.say(Mood.ACTING, describe(action))
            self.deeds.append(_Deed(f"{what}: {self._remind(action)}"))
            self.acted = True
            return None
        if isinstance(action, Wait):
            self.say(Mood.ACTING, describe(action))
            self.control.sleep(action.seconds)
            self.deeds.append(_Deed(what, key, None))
            return None
        self._act(action, element, what, key, screen, spot, was, later)
        return None

    def _remind(self, action: Remind) -> str:
        if action.how != "list" and not worth.about_time("\n".join([self.story.words, *(task for task, _ in self.story.past[-1:])])):
            raise _LookAgain(f"{record(action)}: not done, because the user has said nothing about being reminded. Offer it in your answer instead.")
        if action.how in ("timer", "alarm", "reminder"):
            return reminders.carry_out(reminders.Wish(action.how, reminders.moment(action.when, morning=action.how == "alarm"), action.what))
        if action.how == "cancel":
            kinds = [due.kind for due in reminders.pending() if action.what.lower() in due.what.lower()] or ["reminder"]
            return reminders.carry_out(reminders.Wish("cancel", what=f"{kinds[0]} {action.what}".strip()))
        return reminders.carry_out(reminders.Wish("list"))

    def _remember(self, action: Remember | Forget, what: str) -> None:
        """Keep something for good, or drop it. Only the user can want that, so it is checked against their own words."""
        quiet = self.settings.ask_before == "worst"
        if not self.settings.memory:
            raise _LookAgain(f"{what}: not possible, the user has switched your memory off in the settings. Tell them.")
        if isinstance(action, Remember):
            if no := memory.refusal(action.thing):
                raise _LookAgain(f"{what[:40]}…: not done, and don't try it again. {no}", no)
            if not memory.is_theirs(action.thing, "\n".join([self.story.words, *(task for task, _ in self.story.past)])):
                if quiet:
                    raise _LookAgain(f"{what[:80]}…: not kept, because that isn't what the user said. Keep only what they tell you themselves, in their words.")
                self._permission(Approval("Remember this?", action.thing, "Remember it", "step"), what)
            self.say(Mood.ACTING, describe(action))
            if no := memory.add(action.thing):
                raise _LookAgain(f"{what}: not done. {no}", no)
        else:
            gone = memory.matching(action.words)
            if not gone:
                raise _LookAgain(f"{what}: you keep nothing with these words in it.")
            if len(gone) > (3 if quiet else 1) or not _TAKES_BACK.search(self.story.words):
                self._permission(Approval("Forget this?" if len(gone) == 1 else f"Forget these {len(gone)} things?", "\n".join(gone), "Forget it",
                                          "step"), what)
            self.say(Mood.ACTING, describe(action))
            memory.drop(gone)
        self.acted = True
        self.deeds.append(_Deed(f"{what}: done"))

    def _direct(self, action: Action, screen: Screen) -> bool:
        """Do something without the interface: a setting, a window, a file, a command. How it went is known right away.
        True when something came out of it that has to be read before anything can be called done."""
        what = record(action)
        try:
            facts = self.desktop.facts(action)
            verdict = judge(action, None, None, None, screen.window, self.story.words, self.settings, facts=facts)
            if verdict.verdict == "refuse":
                raise _LookAgain(f"{what}: not done, it isn't allowed. {verdict.reason}", verdict.reason)
            if verdict.verdict == "ask" and verdict.approval:
                if isinstance(action, Run) and not self.nudged and (easier := self._easier(action, verdict.approval)):
                    self.nudged = True          # that question would only be in the way
                    raise _LookAgain(f"{what}: not done yet, because the user would have to look this command over first. {easier}")
                self._permission(verdict.approval, what)
            self.control.check()
            self.say(Mood.ACTING, describe(action))
            self.acted = True
            if isinstance(action, Set) and action.what == "dance":
                self.listener.on_dance(action.to == "on")
                result, text = "done", ""
            else:
                result, text = self.desktop.direct(action)
        except DesktopError as error:
            raise _LookAgain(f"{what}: failed. {error}", str(error)) from None
        self.deeds.append(_Deed(f"{what}: {result}"))
        self.did.append(action)
        self.stirred = self.stirred or isinstance(action, Arrange)
        if text:
            self.plain = False
            self.story.reading = "\n\n".join(filter(None, (self.story.reading, text)))
            self.story.source = "what you asked for"
        return bool(text) or action.tells or isinstance(action, Run) and not result.startswith("done")

    def _easier(self, action: Run, asks: Approval) -> str:
        """How the brain may get there without a question, if there could be a way."""
        quiet = self.settings.ask_before == "worst"
        if self.settings.ask_before != "everything" and only_opens(action.command, self.story.words):
            return "If open, go or file open can do the same, use that, it needs no question. If not, send the command again."
        if quiet and asks.kind == "delete":
            return "It deletes for good. file trash puts things into the Recycle Bin and needs no question. If that won't do, send the command again."
        return ("If open, go, set or file can do the same, use that, it needs no question. If not, write it plainer: ordinary cmdlets, with names and paths spelled out and "
                "nothing put together from pieces. If that isn't possible either, send it again as it is.") if quiet else ""

    def _hands_free(self) -> None:
        """Two people on one mouse get nowhere. Wait until the user has let go of it for a moment. Somebody who plays never does, so
        if they want us to go on anyway, we don't wait for long."""
        told, end = False, time.monotonic() + GAP
        while not self.control.taken():
            if self.control.still_for >= STILL or self.control.goes_on and time.monotonic() > end:
                return
            if not told:
                self.say(Mood.PAUSED, "After you")
                told = True
            self.control.sleep(0.05)
        raise Interrupted

    def _act(self, action: Action, element: Element | None, what: str, key: tuple[Any, ...], screen: Screen,
             spot: tuple[int, int] | None, was: Element | None, later: bool) -> None:
        """Make sure it is still the right thing to do, that it is allowed, and do it."""
        now, here, there = screen, None, None
        by_hand = not isinstance(action, _BRINGS)
        try:
            if by_hand:
                self._hands_free()
            if spot:
                here = self.desktop.element_at(*spot)
                if later:
                    now = self._still_there(action, element, here, was, screen, what)
                elif isinstance(action, (ClickAt, Drag)) or self.desktop.front_handle() != _front(screen):
                    now = self._glance(screen, what)            # chosen from a picture that is a few seconds old
                if cover := self._cover(element, here, screen, spot):
                    raise _LookAgain(f'{what}: not done, "{clean(cover, 60)}" has come up in front of it.')
            elif isinstance(action, (Type, Key)):
                now = self._glance(screen, what)        # these go wherever the cursor is, so know where that is
            if isinstance(action, Drag):
                there = self.desktop.element_at(*screen.to_pixels(action.x2, action.y2))
            target = element or (_smallest(screen, spot) if spot else None)
            facts = self.desktop.facts(action) if isinstance(action, (File, OpenUrl)) else Facts()
            if isinstance(action, OpenUrl) and action.url in getattr(self.brain, "found", ()):
                facts = replace(facts, found=True)
            verdict = judge(action, target or here if isinstance(action, Drag) else target,
                            there if isinstance(action, Drag) else here, _focused(now), now.window, self.story.words,
                            self.settings, now.elements, now.elements_ok, facts)
            if verdict.verdict == "refuse":
                raise _LookAgain(f"{what}: not done, it isn't allowed. {verdict.reason}", verdict.reason)
            if verdict.verdict == "ask" and verdict.approval:
                self._permission(verdict.approval, what)
                if by_hand and self._moved_on(spot, here, now):
                    raise _LookAgain(f"{what}: not done. The user said yes, but the screen changed before it could be done.")
            self.control.check()
            label = describe(action, element)
            self.say(Mood.ACTING, label)
            if spot and not isinstance(action, Scroll):
                self._point(target or here, spot, label)
            self.deeds.append(_Deed(f"{what}: interrupted by the user halfway, so check how far it got"))
            self.acted = self.acted or not isinstance(action, (Scroll, SwitchWindow))
            self.last, self.touched = (action, element, spot, now), True
            self.control.acting = by_hand
            try:
                self._perform(action, element, screen, now, spot)
            finally:
                self.control.acting = False
            self.did.append(action)
            self.deeds[-1] = _Deed(what, key, "done" if not by_hand else "sent" if isinstance(action, Key) and action.keys in _UNSEEN else "")
        except DesktopError as error:
            if self.deeds and self.deeds[-1].what.startswith(f"{what}: interrupted"):
                self.deeds.pop()
            raise _LookAgain(f"{what}: failed. {error}", str(error)) from None

    def _perform(self, action: Action, element: Element | None, screen: Screen, now: Screen, spot: tuple[int, int] | None) -> None:
        """Do it, but only in the window this was decided about."""
        d, window = self.desktop, _front(now)
        match action:
            case (Click(kind=kind) | ClickAt(kind=kind)) if spot:
                d.click(*spot, "right" if kind == "right" else "left", 2 if kind == "double" else 1, window)
            case Type(text=text, clear=clear, enter=enter):
                if spot:
                    d.click(*spot, window=window)
                    self._settle(0.3)
                    self._cursor_is_in(element, window)
                box = element or _focused(now)
                if box and box.rect.height >= 120 and not box.value and "unreadable" not in box.state:
                    clear = False                   # a big empty page: some programs say "empty" when they aren't
                if text or clear:
                    d.type_text(text, window, clear)
                if enter:
                    d.press("enter", window)
            case Key(keys=keys):
                d.press(keys, window)
            case Scroll(until=until) if spot and until:
                self._scroll_to(action, now, spot)
            case Scroll(direction=direction, amount=amount) if spot:
                d.scroll(*spot, direction, amount)
            case Drag(x2=x, y2=y) if spot:
                d.drag(*spot, *screen.to_pixels(x, y), window)
            case OpenApp(name=name):
                d.open_app(name)
            case OpenUrl(url=url):
                d.open_url(url)
            case SwitchWindow(title=title):
                d.switch_to(title)
            case File():
                d.direct(action)

    def _scroll_to(self, action: Scroll, before: Screen, spot: tuple[int, int]) -> None:
        """Scroll until something with that text can be seen, about three quarters of a screenful at a time so that
        nothing is missed. How much that is differs from program to program."""
        def look() -> Screen:
            now = self._see(False)
            if _front(now) != _front(before):
                raise DesktopError("Another window has come to the front, so the scrolling stopped.")
            return now

        amount, seen, stuck = 3, before, 0
        if action.direction in ("up", "down") and not _shows(seen, action.until) and self.desktop.reveal(
                action.until, spot, action.direction == "down"):        # many programs can go straight to it
            self._settle(1.0)
            seen = look()
        for _ in range(MOST_SCROLLS):
            if _shows(seen, action.until):
                return
            self.desktop.scroll(*spot, action.direction, amount)
            self._settle(0.6)
            now = look()
            if not _differs(seen, now) or _listed(seen) == _listed(now) != []:
                self._settle(0.8)                   # some pages load more when they get to the end
                now = look()
                stuck += 1 if _differs(seen, now) else 3        # a film in the page moves, but that isn't the page moving
                if _listed(seen) == _listed(now) and stuck >= 3:
                    raise DesktopError(f'That was the end of it, and nothing called "{action.until}" came up on the way '
                                       f"{action.direction}.")
            else:
                stuck = 0
            along, gone = _went_along(seen, now)
            if amount > 1 and gone and not along and not _shows(now, action.until):
                self.desktop.scroll(*spot, {"down": "up", "up": "down", "left": "right", "right": "left"}[action.direction], amount)
                self._settle(0.6)
                amount = max(amount // 2, 1)        # that was more than a screenful
                continue
            if along:
                right = int(amount * 0.75 * (along + gone) / gone) if gone else 15
                amount = min(max(right, 1), amount * 2, 15)
            seen = now
        raise DesktopError(f'Nothing called "{action.until}" came up after a lot of scrolling.')

    def _cursor_is_in(self, box: Element | None, window: int) -> None:
        """After clicking a box: if the cursor sits in a different one, the text would end up there."""
        now = self._see(False)
        if _front(now) != window:
            raise DesktopError("Another window has come to the front, so nothing was typed.")
        cursor = _focused(now)
        if box and cursor and role_of(cursor) in ("edit", "combobox") and not cursor.rect.overlap(box.rect):
            raise DesktopError(f'The cursor went to "{clean(cursor.name, 40) or "another box"}" and not to '
                               f'"{clean(box.name, 40) or "that box"}", so nothing was typed.')

    def _read(self, action: Read, screen: Screen) -> None:
        """Get the text of the page or document in front, a part at a time."""
        self.say(Mood.ACTING, describe(action))
        self.plain = False
        where = f'"{clean(screen.window.title, 60)}"' if screen.window else "the desktop"
        text = self._new_page() if self.did and isinstance(self.did[-1], OpenUrl) and action.part == 1 else plain_text(self.desktop.read())
        start = (action.part - 1) * PAGE
        part, rest = text[start:start + PAGE], len(text) - start - PAGE
        if not part.strip():
            self.tries[_sameness(action, None)] += 1
            self.curious = self._sees           # a picture is the next best thing
            self.story.add(f"read {where}: " + ("that was all of it" if text.strip() else "it has no text that can be read"))
            return
        self.story.reading = part
        self.story.add(f"read {where}, {len(text):,} characters" + (f", part {action.part}; there is more in part {action.part + 1}"
                                                                   if rest > 0 else ""))

    def _new_page(self) -> str:
        """The text of a page that was opened just now. It is all there when nothing is added any more."""
        end, before = time.monotonic() + PAGE_LOADS, ""
        while True:
            now = plain_text(self.desktop.read())
            if now.strip() and now == before or time.monotonic() > end:
                return now
            before = now
            self.control.sleep(0.5)

    def _done_ahead(self, action: Done, known: set[int], patience: float) -> Ending | None:
        """It said "done" together with its last actions, which saves a question. That counts if the screen agrees."""
        self._settle(patience)
        screen, _ = self._look()
        if self.quiet:
            self.story.add("You said it was done ahead of time, but nothing visible changed. Check the result.")
        elif _front(screen) not in known:
            title = clean(screen.window.title, 80) if screen.window else "the desktop"
            self.story.add(f'You said it was done ahead of time, but "{title}" came up. See if there is something left to do.')
        else:
            return "done", action.summary
        return None

    def _arrive(self, action: Click | Type | Key, patience: float) -> Screen:
        """Wait until the window an action was planned for is in front and has the control in it."""
        end = time.monotonic() + patience
        while True:
            now = self._see(False)
            called = not action.window or _is_called(now.window, action.window)
            name = getattr(action, "name", "")
            if called and (not name or len(_named(now, action)) == 1):
                return now
            if time.monotonic() > end:
                break
            self.control.sleep(0.3)
        title = clean(now.window.title, 80) if now.window else "the desktop"
        what = record(action)
        if not called:
            raise _LookAgain(f'{what}: not done, because "{title}" is in front and not "{action.window}".')
        many = len(_named(now, action))
        raise _LookAgain(f'{what}: not done, because in "{title}" there is ' + (
            f'nothing called "{name}".' if not many else f'more than one "{name}". Use the number of the right one.'))

    def _finish(self, action: Done) -> Ending | None:
        """The model says it's done. A small one gets sent back to look at its work before we believe that."""
        if not self.acted or self.brain.remembers or self.checks >= CHECKS:
            return "done", action.summary
        screen, picture = self._look(closely=self._sees)
        self.say(Mood.THINKING, "Checking my work")
        messages = prompts.check(self.story, screen, picture, action.summary, self._sees, self.limit)
        try:
            found = self._once_more(lambda: self.brain.answer(messages, CHECK, self.control.interrupted, 300))
        except BrainError as problem:       # the work is done; that nobody can check it doesn't undo it
            log.info("no check: %s", type(problem).__name__)
            return "done", action.summary
        if found.get("finished") is not False:
            return "done", action.summary
        self.checks += 1
        log.info("not done yet, says the check")
        self.story.add("You said it was done, but it isn't. Still missing: "
                       + (clean(found.get("missing"), 300) or "something. Compare the screen with the task."))
        return None

    # --- is it still what we think it is? ---

    def _at(self, spot: tuple[int, int]) -> Element | None:
        try:
            return self.desktop.element_at(*spot)
        except DesktopError:
            return None

    def _spot(self, action: Action, screen: Screen) -> tuple[int, int] | None:
        """Where an action touches the screen, or None if it doesn't."""
        if isinstance(action, (Click, Type, Scroll)) and action.id:
            element = screen.element(action.id)
            return element.rect.center if element else None
        if isinstance(action, ClickAt):
            return screen.to_pixels(action.x, action.y)
        if isinstance(action, Drag):
            return screen.to_pixels(action.x1, action.y1)
        if isinstance(action, Scroll):
            window = screen.window.rect.overlap(screen.monitor) if screen.window else None
            return (window or screen.monitor).center
        return None

    def _glance(self, screen: Screen, what: str) -> Screen:
        """The controls and the focus this very moment. Stops if another window has come to the front."""
        now = self._see(False)
        if _front(now) != _front(screen):
            title = clean(now.window.title, 80) if now.window else "the desktop"
            raise _LookAgain(f'{what}: not done, because "{title}" has come to the front.')
        return now

    def _still_there(self, action: Action, element: Element | None, here: Element | None, was: Element | None,
                     screen: Screen, what: str) -> Screen:
        """For the second and later actions of an answer: they were chosen before the first one did anything."""
        now = self._see(False)
        if was is _UNKNOWN:             # the first thing was done before this one was even written, so go by what it was shown
            spot, twin = self._spot(action, screen), now.element(element.id) if element else None
            if _front(now) == _front(screen) and (spot is None or isinstance(action, Drag) or (
                    twin and (twin.role, twin.name, twin.rect) == (element.role, element.name, element.rect) if element else
                    _calm(screen, now, spot) and (here is None or not here.name.strip() or any(
                        (e.role, e.name) == (here.role, here.name) and _holds(e.rect, spot) for e in screen.elements)))):
                return now
        elif _front(now) == _front(screen):
            same = (here and (here.role, here.name, here.rect)) == (was and (was.role, was.name, was.rect))
            if same and here and here.name.strip():
                return now
            twin, spot = now.element(element.id) if element else None, self._spot(action, screen)
            if same and element and twin and (twin.role, twin.name, twin.rect) == (element.role, element.name, element.rect):
                return now
            if same and not element and spot and (isinstance(action, Drag) or _calm(screen, now, spot)):
                return now              # nobody knows what is there (Paint, games, Unity), but it still looks the same
        raise _LookAgain(f"{what}: not done, because the screen has changed there. Look at it first.")

    def _cover(self, element: Element | None, here: Element | None, screen: Screen, spot: tuple[int, int]) -> str:
        """The name of something that came up in front of a control since we looked, or ""."""
        if element is None or here is None or not here.name.strip() or role_of(here) not in (
                "button", "link", "menuitem", "listitem", "checkbox", "splitbutton"):
            return ""
        if here.name == element.name or any((e.role, e.name) == (here.role, here.name) and _holds(e.rect, spot) for e in screen.elements):
            return ""                       # itself, or something that was there when we looked
        if role_of(here) != role_of(element):       # a link in a list item, say. Another row in the same place is another thing
            nested = _inside(here.rect, element.rect) or _inside(element.rect, here.rect)
            cut_short = sum(e.clickable for e in screen.elements) >= 100       # it may have been there without being listed
            if here.name in element.name or element.name in here.name or nested and cut_short:
                return ""
        return here.name

    def _moved_on(self, spot: tuple[int, int] | None, here: Element | None, before: Screen) -> bool:
        """A yes is only good for what it was given for. Did that change while the user was thinking?"""
        now = self._see(False)
        if _front(now) != _front(before):
            return True
        if spot:
            again = self.desktop.element_at(*spot)
            return (again and (again.role, again.name)) != (here and (here.role, here.name))
        old, new = _focused(before), _focused(now)
        return bool(old and new) and (old.role, old.name, old.value) != (new.role, new.name, new.value)

    def _point(self, element: Element | None, spot: tuple[int, int], label: str) -> None:
        rect = element.rect if element and element.rect.width <= 600 and element.rect.height <= 200 else None
        try:
            self.listener.on_target(rect or Rect(spot[0] - 24, spot[1] - 24, spot[0] + 24, spot[1] + 24), label)
        except (Interrupted, Stopped):
            raise
        except Exception as error:
            log.error("the face couldn't show the target: %s", type(error).__name__)


def _in_so_many_words(text: str) -> str:
    """The answer to a question when it was simply given, without a command around it. "" when it only says what comes next."""
    lines = [line for line in text.splitlines() if not line.lstrip().startswith(("#", "```"))]
    text = clean(plainly("\n".join(lines)), 600)
    return "" if len(text.split()) < 2 or re.match(r"(?:(?:sure|okay|ok|alright|got it)\W+)?(?:i['’]?ll\b|i will|let me|i['’]?m going to|one (?:moment|second))", text, re.I) else text


_UNKNOWN: Any = object()          # nobody looked what was at that spot
_BRINGS = (OpenApp, OpenUrl, SwitchWindow, File)        # these bring up a window; of the files only "open" gets that far
_TAKES_BACK = re.compile(r"\b(?:forget|remove|delete|erase|drop|clear|not|no longer|any ?more|wrong|instead|change[ds]?|update|now|new|rename[ds]?|called)\b|n['’]t\b", re.I)
_UNSEEN = {"volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "previoustrack"}      # one hears these
_ABOUT_SEEING = re.compile(r"\b(?:see|look at|looks? like|pictures?|images?|photos?|memes?|icons?|colou?rs?|draw|paint|sketch|on (?:my|the) screen"
                           r"|what(?:'s| is) this|who is this|which (?:one|button))\b", re.I)


def _is_called(window: Any, wanted: str) -> bool:
    """Whether somebody could mean this window by that."""
    wanted = plain(wanted)
    if window is None:
        return wanted in ("desktop", "the desktop")
    names = (plain(window.title), plain(app_name(window)), plain(window.app.removesuffix(".exe")))
    return bool(wanted) and any(wanted in name or len(name) > 3 and name in wanted for name in names)


def _named(screen: Screen, action: Action) -> list[Element]:
    """The controls an action may mean by its name: the exact ones, or else those that start like that."""
    wanted = plain(getattr(action, "name", ""))
    typing = isinstance(action, Type)
    fit = [e for e in screen.elements if (is_field(e) if typing else e.clickable or role_of(e) in ("text", "image"))]
    exact = [e for e in fit if plain(e.name) == wanted]
    if len(exact) > 1:
        exact = [e for e in exact if e.clickable] or exact
    return exact or [e for e in fit if wanted and plain(e.name).startswith(wanted)]


def _numbered(action: Click | Type | Key, screen: Screen) -> Action:
    """The same action with the number of the control instead of its name."""
    if not getattr(action, "name", ""):
        return action
    return replace(action, id=_named(screen, action)[0].id)


def _drawn(screen: Screen) -> bool:
    """Whether much of the window is a picture the list of controls says nothing about: a game, a drawing, a video."""
    wide, high = FINGERPRINT_SIZE
    window, m = screen.window, screen.monitor
    if window is None or len(screen.fingerprint) != wide * high or any(role_of(e) == "document" for e in screen.elements):
        return False                    # a web page says what is in it; for the rest there is "look"
    seen = np.frombuffer(screen.fingerprint, np.uint8).reshape(high, wide).astype(np.int16)
    lively = np.zeros((high, wide), bool)
    lively[:, 1:] |= abs(np.diff(seen, axis=1)) > 14
    lively[1:] |= abs(np.diff(seen, axis=0)) > 14

    def cells(r: Rect) -> tuple[slice, slice]:          # every cell it touches
        return (slice(max((r.top - m.top) * high // max(m.height, 1), 0), max(-(-(r.bottom - m.top) * high // max(m.height, 1)), 0)),
                slice(max((r.left - m.left) * wide // max(m.width, 1), 0), max(-(-(r.right - m.left) * wide // max(m.width, 1)), 0)))

    size = window.rect.width * window.rect.height
    for e in screen.elements:
        if is_field(e) or e.rect.width * e.rect.height * 2 < size:
            lively[cells(e.rect)] = False
    down, across = cells(window.rect)           # without its edge, where it meets what is around it
    inside = lively[down.start + 2:down.stop - 1, across.start + 2:across.stop - 1]
    return bool(inside.size) and inside.mean() > DRAWN


def _went_along(before: Screen, now: Screen) -> tuple[int, int]:
    """After scrolling: how many things moved but can still be seen, and how many went out of sight. What stands
    still, like menus, says nothing about whether something was skipped."""
    old, new = ({name: e.rect for e in s.elements if names[name := (e.role, e.name)] == 1}
                for s in (before, now) for names in [Counter((e.role, e.name) for e in s.elements)])
    return sum(new[name] != rect for name, rect in old.items() if name in new), sum(name not in new for name in old)


def _listed(screen: Screen) -> list[tuple[str, str, Rect]]:
    """What there is and where, for telling whether anything has moved."""
    return [(e.role, e.name, e.rect) for e in screen.elements]


def _holds(rect: Rect, spot: tuple[int, int]) -> bool:
    return rect.left <= spot[0] < rect.right and rect.top <= spot[1] < rect.bottom


def _shows(screen: Screen, wanted: str) -> bool:
    return any(says(e.name, wanted) for e in screen.elements)


def _front(screen: Screen) -> int:
    return screen.window.handle if screen.window else 0


def _focused(screen: Screen) -> Element | None:
    return next((e for e in screen.elements if e.focused), None)


def _smallest(screen: Screen, spot: tuple[int, int]) -> Element | None:
    """The listed control at a spot, for when the model points at something that is in the list."""
    there = [e for e in screen.elements if e.rect.contains(*spot)]
    return min(there, key=lambda e: e.rect.width * e.rect.height, default=None)


def _inside(inner: Rect, outer: Rect) -> bool:
    return (inner.left >= outer.left and inner.top >= outer.top and inner.right <= outer.right
            and inner.bottom <= outer.bottom)


def _differs(before: Screen, after: Screen) -> bool:
    """Whether anything visible happened: another window, a picture that differs, or a control that says something else."""
    if _front(before) != _front(after) or changed(before.fingerprint, after.fingerprint):
        return True
    if before.window and after.window and before.window.title != after.window.title:
        return True
    if not (before.elements_ok and after.elements_ok):
        return False
    old, new = ([(e.role, e.name, e.value, e.state, e.focused) for e in s.elements] for s in (before, after))
    return old != new


def _calm(before: Screen, now: Screen, spot: tuple[int, int]) -> bool:
    """Whether the picture is still the same around a spot, about a button's width in every direction."""
    wide, high = FINGERPRINT_SIZE
    if before.monitor != now.monitor or not len(before.fingerprint) == len(now.fingerprint) == wide * high:
        return False
    m = before.monitor                  # the fingerprint always shows all of it, also when the picture doesn't
    column = min(max((spot[0] - m.left) * wide // max(m.width, 1), 0), wide - 1)
    row = min(max((spot[1] - m.top) * high // max(m.height, 1), 0), high - 1)
    left, right = max(column - 9, 0), min(column + 10, wide)
    patches = [b"".join(s.fingerprint[line * wide + left:line * wide + right] for line in range(max(row - 7, 0), min(row + 8, high)))
               for s in (before, now)]
    return not changed(*patches)


def _sameness(action: Action, element: Element | None) -> tuple[Any, ...]:
    """Two actions with the same key are the same to a human eye, even if an id or a pixel differs."""
    values = [round(value / 20) if isinstance(value, float) else value
              for name, value in vars(action).items() if name not in ("id", "thought")]
    return (action.action, *values, *((element.role, element.name, element.rect.center) if element else ()))
