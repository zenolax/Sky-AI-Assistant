"""The switchboard for stop, pause and change of plan. Shared by the orb, the watcher and the agent."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .contracts import Interrupted, Stopped


class Control:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self.interrupted = threading.Event()    # set for as long as the task is stopped or paused
        self._running = self._stopped = self._paused = False
        self._steering: list[str] = []
        self.acting = False                     # the agent has its hands on the mouse or the keyboard right now
        self.goes_on = False                    # the user's hands on them are no reason to stop
        self.on_taken: Callable[[], None] = lambda: None        # called when the task waits because the user has clicked or typed
        self._moved, self._taken = -1e9, False

    # --- called by the user's side ---

    def stop(self) -> None:
        with self._cond:
            if self._running:
                self._stopped = True
                self.interrupted.set()
                self._cond.notify_all()

    def pause(self) -> None:
        with self._cond:
            if self._running and not self._stopped:
                self._paused = True
                self.interrupted.set()

    def touched(self, kind: str) -> bool:
        """The user is at the mouse or the keyboard: "move", "click" or "key". True when the task has to stop for that, because the
        agent is at them, too. While it only thinks, looks something up or answers it can go on; see taken() for what comes then."""
        self._moved = time.monotonic()
        if self.goes_on:
            return False
        self._taken = self._taken or kind != "move"
        return self.acting

    def resume(self) -> None:
        with self._cond:
            self._paused = self._taken = False
            if not self._stopped:
                self.interrupted.clear()
            self._cond.notify_all()

    def steer(self, text: str) -> None:
        """Add an instruction to the running task. Carries on if it was paused."""
        if text.strip():
            with self._cond:
                self._steering.append(text.strip())
        self.resume()

    # --- called by the agent's side ---

    def begin(self) -> None:
        with self._cond:
            self._running, self._stopped, self._paused = True, False, False
            self.acting, self.goes_on, self._moved, self._taken = False, False, -1e9, False
            self._steering.clear()
            self.interrupted.clear()

    def end(self) -> None:
        with self._cond:
            self._running = self._paused = self.acting = False

    @property
    def waiting(self) -> bool:
        """Whether the user has said something that nobody has taken in yet."""
        return bool(self._steering)

    def take_steering(self) -> list[str]:
        with self._cond:
            taken, self._steering = self._steering, []
            return taken

    def check(self) -> None:
        """Call between small steps. Raises Interrupted when the user stopped or paused."""
        if self.interrupted.is_set():
            raise Interrupted

    @property
    def still_for(self) -> float:
        """How many seconds ago the user last had their hands on the mouse or the keyboard."""
        return time.monotonic() - self._moved

    def taken(self) -> bool:
        """Asked before the agent takes the mouse or the keyboard: has the user clicked or typed since the task began, or since they
        last said that it can go on? Then it is paused now, until they say so again."""
        if not self._taken or self.goes_on:
            return False
        self.pause()
        self.on_taken()
        return True

    def sleep(self, seconds: float) -> None:
        if self.interrupted.wait(seconds):
            raise Interrupted

    def wait_while_paused(self) -> None:
        with self._cond:
            while self._paused and not self._stopped:
                self._cond.wait()
            if self._stopped:
                raise Stopped

    @property
    def running(self) -> bool:
        return self._running

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def paused(self) -> bool:
        return self._paused
