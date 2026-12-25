"""Brains for people with an API key: OpenAI, Google and others that speak the same language.

All of them take the questions of client.py. These are bigger than what runs at home, so they get treated like Claude: they keep the
conversation, plan ahead, and are listened to while they are still writing. New models come every month, so nothing in here knows
one by its full name; it goes by the family and takes the newest.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from typing import Any, NamedTuple

from ..contracts import Interrupted
from . import prompts
from .actions import BadAnswer, Forgotten, find_object
from .client import Brain, BrainInfo, sees

log = logging.getLogger("sky.brain")

ROOM = 6000             # tokens for one answer, thinking included
BIG = 60_000            # tokens in a conversation, after which it is cheaper to start a new one
PICTURES = 6            # in one conversation; then only the newest stays
STALE = 900.0           # seconds after which the other side has forgotten what it had read already


class Service(NamedTuple):
    id: str
    name: str
    url: str
    keys: str                           # the page where people get a key
    wants: tuple[str, ...] = ()         # which models are the right size for this, best first; the number is their version
    note: str = ""


_FLASH, _TERRA, _SOL = r"gemini-([\d.]+)-flash", r"gpt-([\d.]+)-terra", r"gpt-([\d.]+)-sol"
SERVICES = (
    Service("openai", "OpenAI", "https://api.openai.com/v1", "https://platform.openai.com/api-keys", (_TERRA, _SOL, r"gpt-([\d.]+)-mini", r"gpt-([\d.]+)"),
            "You pay OpenAI for what you use. A ChatGPT plan doesn't cover it."),
    Service("google", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "https://aistudio.google.com/apikey", (_FLASH, r"gemini-([\d.]+)-\w+"),
            "Use a paid key. On the free tier Google learns from what you send, people may read it, and I send what is on your screen."),
    Service("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "https://openrouter.ai/settings/keys", (f"openai/{_TERRA}", f"google/{_FLASH}", f"openai/{_SOL}"),
            "One key for the models of everybody. You pay OpenRouter for what you use."),
    Service("xai", "xAI Grok", "https://api.x.ai/v1", "https://console.x.ai", (r"grok-([\d.]+)", r"grok-([\d.]+)-\w+"), "You pay xAI for what you use."),
    Service("mistral", "Mistral", "https://api.mistral.ai/v1", "https://console.mistral.ai/api-keys", (r"mistral-medium-latest", r"mistral-large-latest", r"mistral-small-latest"),
            "You pay Mistral for what you use."),
    Service("groq", "Groq", "https://api.groq.com/openai/v1", "https://console.groq.com/keys", (r"openai/gpt-oss-(\d+)b",),
            "Very fast. Its models can't see pictures, so I work from the list of buttons."),
    Service("other", "Something else", "", "", (), "Any server that takes the same questions as OpenAI."),
)
_BY_ID = {service.id: service for service in SERVICES}


def service(name: str) -> Service:
    return _BY_ID.get(name, SERVICES[0])


def pick(brains: list[BrainInfo], wants: tuple[str, ...]) -> list[BrainInfo]:
    """The same models, with the one to use first."""
    def rank(brain: BrainInfo) -> tuple:
        name = brain.model.removeprefix("models/")
        for n, pattern in enumerate(wants):
            if found := re.fullmatch(pattern, name):
                version = tuple(int(part) for part in re.findall(r"\d+", found[1])) if found.groups() else ()
                return n, tuple(-part for part in version)
        return len(wants), ()
    return sorted(brains, key=rank)


def known(settings: Any) -> BrainInfo | None:
    """The model from the settings, if there is one. Then nobody has to ask for the list first."""
    wanted, chosen = settings.brain_model.strip(), service(settings.brain_service)
    if not wanted or not chosen.url:
        return None
    from .client import label_of
    return BrainInfo(chosen.url, wanted, label_of(wanted), chosen.name, sees(wanted), True)


class Talker(Brain):
    """A model that remembers the conversation, because we send all of it along every time. What is the same as before costs next to
    nothing, as all of them keep that at hand for a while."""

    remembers = batches = streams = True

    def __init__(self, info: BrainInfo, key: str = "") -> None:
        super().__init__(replace(info, loaded=True), key)
        self._system = {"role": "system", "content": prompts.system(info.can_see, batches=True, pixels=False, searches=False)}
        self._said: list[dict[str, Any]] = []       # the conversation
        self._last = 0.0
        self._extras = True
        self.size = self.spent = 0

    @property
    def fresh(self) -> bool:
        """Whether the next question should start a new conversation."""
        return not self._said or self.size > BIG or self.size > BIG / 3 and time.monotonic() - self._last > STALE

    def forget(self) -> None:
        self._said, self.size = [], 0

    def answer(self, messages: list[dict[str, Any]], schema: dict[str, Any] | None, interrupted: threading.Event, max_tokens: int = 500) -> dict[str, Any]:
        text = "".join(self.stream(messages, interrupted))
        if (found := find_object(text)) is None:
            raise BadAnswer(text)
        return found

    def stream(self, messages: list[dict[str, Any]], interrupted: threading.Event) -> Iterator[str]:
        """The answer piece by piece, and "" once it is complete. A recap in front starts a new conversation."""
        if messages[0]["role"] == "recap":
            self.forget()
        elif not self._said:
            raise Forgotten("The conversation is gone.")
        asked = _lighter([*self._said, *(m for m in messages if m["role"] != "recap")])
        pieces: queue.SimpleQueue = queue.SimpleQueue()
        enough, said, heard = threading.Event(), "", False

        def work() -> None:
            try:
                self._ask([self._system, *asked], None, enough, ROOM, pieces.put)
                pieces.put(None)
            except BaseException as problem:
                pieces.put(problem)
        threading.Thread(target=work, name="talker", daemon=True).start()
        try:
            while True:
                if interrupted.is_set():
                    heard = True                # it has been asked, and won't be asked again
                    raise Interrupted
                try:
                    piece = pieces.get(timeout=0.02)
                except queue.Empty:
                    continue
                if isinstance(piece, BaseException):
                    raise piece
                if piece is None:
                    heard = True
                    break
                said += piece
                yield piece
            yield ""
        finally:
            enough.set()                    # nobody listens any more, so it can stop
            if said or heard:
                self._said, self._last = [*asked, {"role": "assistant", "content": said or "(no answer)"}], time.monotonic()

    def _used(self, usage: dict[str, Any]) -> None:
        """What the server says a question took."""
        def count(what: Any) -> int:
            return what if isinstance(what, int) and what > 0 else 0
        details = usage.get("prompt_tokens_details")
        known_already = count(details.get("cached_tokens")) if isinstance(details, dict) else 0
        self.size = count(usage.get("prompt_tokens")) + count(usage.get("completion_tokens"))
        self.spent += max(self.size - known_already, 0)

    def _body(self, messages: list[dict[str, Any]], schema: dict[str, Any] | None, max_tokens: int) -> dict[str, Any]:
        body = super()._body(messages, schema, max_tokens)
        for local in ("chat_template_kwargs", "cache_prompt"):
            body.pop(local, None)
        return body | ({"reasoning_effort": "low", "stream_options": {"include_usage": True}} if self._extras else {})

    def warm_up(self, interrupted: threading.Event) -> None:
        """There is nothing to load, and every question costs money."""


def _lighter(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The conversation without its old pictures, once there are many."""
    def pictures(message: dict[str, Any]) -> int:
        return sum(part.get("type") == "image_url" for part in message["content"]) if isinstance(message["content"], list) else 0
    if sum(map(pictures, messages)) <= PICTURES:
        return messages
    newest = max(n for n, message in enumerate(messages) if pictures(message))
    return [message if n == newest or not pictures(message) else
            message | {"content": [part if part.get("type") != "image_url" else {"type": "text", "text": "(an older picture)"} for part in message["content"]]}
            for n, message in enumerate(messages)]
