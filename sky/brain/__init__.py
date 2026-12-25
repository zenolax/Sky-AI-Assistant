"""The brain: decides what to do next. This is the one way in for the rest of the program.

Heavy imports wait until they are needed, so importing this costs next to nothing.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Protocol

from ..contracts import BrainError
from .agent import Agent

if TYPE_CHECKING:
    from ..config import Settings
    from .client import BrainInfo

__all__ = ["Agent", "Brain", "BrainStatus", "Nobody", "brain_status", "find_brains", "look_at_plan", "open_brain"]
log = logging.getLogger("sky.brain")


class Brain(Protocol):
    """What the agent needs from a brain, whichever one it is."""
    label: str          # e.g. "Claude Sonnet" or "Qwen3.5 9B"
    can_see: bool       # takes pictures; may turn False when a server refuses one
    remembers: bool     # keeps the conversation, so it only gets what is new
    pixels: bool        # points in pixels of the picture instead of on the 0-1000 grid
    batches: bool       # may answer with several actions at once

    def answer(self, messages: list[dict[str, Any]], schema: dict[str, Any], interrupted: threading.Event,
               max_tokens: int = 500) -> dict[str, Any]: ...
    def warm_up(self, interrupted: threading.Event) -> None: ...
    def forget(self) -> None: ...       # start a new conversation
    def close(self) -> None: ...


@dataclass(frozen=True)
class BrainStatus:
    ok: bool
    label: str          # which brain
    detail: str         # one sentence about how it is
    fix: str = ""       # what would help: "", "install", "sign_in", "key" or "start_server"


def open_brain(settings: Settings) -> Brain:
    """The brain the user picked, ready to be asked. Raises BrainError with a sentence for the user."""
    if settings.brain == "claude":
        from .. import usage
        from .claude import NOT_INSTALLED, NOT_SIGNED_IN, ClaudeBrain, find_claude, pays_per_use, sign_in_state
        program = find_claude(settings)
        if program is None:
            raise BrainError(NOT_INSTALLED)
        if not pays_per_use() and sign_in_state(program)[0] is False:
            raise BrainError(NOT_SIGNED_IN)
        return ClaudeBrain(program, settings.claude_model, can_see=settings.screenshots != "never", books=usage)
    from .client import Brain as LocalBrain, search
    settings = replace(settings)        # as they are now: somebody may be changing them while we ask around
    if settings.brain == "key":
        from .services import Talker, known
        if settings.key and (model := known(settings)):
            return Talker(model, settings.key)
    brains, problem = search(settings)
    if not brains:
        raise BrainError(problem)
    if settings.brain == "key":
        return Talker(brains[0], settings.key)
    # The key belongs to the address the user typed in with it, never to whatever answers on a local port.
    return LocalBrain(brains[0], settings.key if settings.address else "")


class Nobody:
    """Stands in for a brain that can't be reached. The volume, a timer or 15% of 80 need none, and all else gets to hear what is wrong."""
    label, fresh, size, spent = "no brain", False, 0, 0
    can_see = batches = remembers = pixels = searches = False

    def __init__(self, problem: str) -> None:
        self._problem = problem

    def answer(self, *_: Any) -> dict[str, Any]:
        raise BrainError(self._problem)

    stream = answer

    def warm_up(self, *_: Any) -> None: pass
    def forget(self) -> None: pass
    def close(self) -> None: pass


def brain_status(settings: Settings) -> BrainStatus:
    """How the picked brain is doing. Never raises; takes up to 15 seconds, so not for the Qt thread."""
    try:
        if settings.brain == "claude":
            from .claude import NOT_INSTALLED, NOT_SIGNED_IN, find_claude, pays_per_use, sign_in_state
            label, program = f"Claude {settings.claude_model.capitalize()}", find_claude(settings)
            if program is None:
                return BrainStatus(False, label, NOT_INSTALLED, "install")
            signed_in, plan = sign_in_state(program)
            if key := pays_per_use():
                return BrainStatus(True, label, f"Claude Code goes by {key}, which is set on this PC, so you pay per use.")
            if signed_in is False:
                return BrainStatus(False, label, NOT_SIGNED_IN, "sign_in")
            if plan == "api":
                return BrainStatus(True, label, "Signed in without a Claude plan, so Anthropic bills you per use.")
            return BrainStatus(True, label, f"Signed in with your {plan.capitalize()} plan." if plan else
                               "Claude Code is ready." if signed_in else "Claude Code is installed.")
        from .client import search
        settings = replace(settings)
        brains, problem = search(settings)
        if settings.brain == "key":
            from .services import service
            chosen = service(settings.brain_service)
            if not brains:
                return BrainStatus(False, chosen.name, problem, "key")
            return BrainStatus(True, brains[0].label, chosen.note)
        if not brains:
            return BrainStatus(False, "Local brain", problem, "start_server")
        best = brains[0]
        return BrainStatus(True, best.label, f"On {best.server}. " + (
            "It can see your screen." if best.can_see else "It can't see pictures, so it works from the list of controls."))
    except Exception as error:
        return BrainStatus(False, "Brain", f"I couldn't check my brain ({type(error).__name__}).",
                           {"claude": "", "key": "key"}.get(settings.brain, "start_server"))


def look_at_plan(settings: Settings) -> None:
    """Have usage.py learn how full the user's Claude plan is. Takes a second or two, and nothing from the plan. Never raises."""
    try:
        from .. import usage
        from .claude import find_claude, look_at_plan as look
        if program := find_claude(settings):
            look(program, usage)
    except Exception as error:
        log.info("couldn't look at the plan: %s", type(error).__name__)


def find_brains(settings: Settings) -> list[BrainInfo]:
    """Every model on the local servers, or on the one in the settings, best first."""
    from .client import find_brains as find
    return find(settings)
