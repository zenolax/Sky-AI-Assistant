"""The local brain: any OpenAI-compatible server, usually llama.cpp on this PC.

It finds a server, picks the best model there and asks for one JSON answer at a time. Servers differ in
what they accept, so when one turns a question down the brain changes the one thing it complained about,
asks again, and remembers what worked.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Any, Awaitable, TypeVar
from urllib.parse import urlsplit, urlunsplit

import httpx

from ..contracts import BrainError, Interrupted
from . import prompts
from .actions import BadAnswer, Hiccup, TooMuch, find_object

log = logging.getLogger("sky.brain")
T = TypeVar("T")

CONNECT = 3.0           # seconds to get through to the server
FIRST_TOKEN = 180.0     # a big model can take more than a minute to load
BUSY = 20.0             # as long do we wait for somebody else's server to have time for us
NEXT_TOKEN = 30.0
SCAN = 1.4              # Windows takes 2 s to say that nobody listens on a port, so don't wait for it
LONGEST = 40_000        # characters; whatever is longer than this is not an answer any more
PLACES = ((18881, "Open WebUI"), (8080, "llama.cpp"), (1234, "LM Studio"), (11434, "Ollama"))


@dataclass(frozen=True)
class BrainInfo:
    """One model on one server."""
    url: str            # where the API starts, usually ending in /v1
    model: str
    label: str          # short name for people, e.g. "Qwen3.5 9B"
    server: str         # "Open WebUI", "LM Studio", "Ollama", "llama.cpp" or the name of the computer
    can_see: bool
    loaded: bool = False


# --- finding one ---

def find_brains(settings: Any) -> list[BrainInfo]:
    """Every usable model, best first. Empty when no server answers."""
    return search(settings)[0]


def search(settings: Any) -> tuple[list[BrainInfo], str]:
    """The same, and in plain English why the list is empty if it is."""
    from .services import pick, service
    chosen = service(settings.brain_service) if settings.brain == "key" else None
    if chosen and not settings.key:
        return [], f"I need a key from {chosen.name} for that." if chosen.url else "I need an address and a key for that."
    if chosen and chosen.url or settings.address:
        try:
            url = chosen.url if chosen and chosen.url else tidy(settings.address)
            brains = _ask_server(url, settings.key)
        except BrainError as problem:
            return [], str(problem)
        if chosen and chosen.url:
            brains = [BrainInfo(b.url, b.model, b.label, chosen.name, b.can_see, True) for b in brains]
        wanted = settings.brain_model.strip()
        if wanted and not any(b.model == wanted for b in brains):       # the user knows better than the list
            brains.insert(0, BrainInfo(url, wanted, label_of(wanted), _server_name(url), sees(wanted)))
        if not brains:
            return [], f"{_server_name(url)} is there, but it has no model I can use."
    elif chosen:
        return [], "I need the address of the server for that."
    else:
        brains = _run(_scan())
    brains = pick(sorted(brains, key=_rank), chosen.wants if chosen else ())
    brains.sort(key=lambda b: b.model != settings.brain_model.strip())
    return brains, "" if brains else "I can't find a model server on this PC. Open Ollama or Open WebUI, or LM Studio and start its server there, and try again."


def tidy(url: str) -> str:
    """The address of a server, however the user typed it."""
    url = url.strip()
    try:
        if "://" not in url:
            url = ("http://" if is_local("//" + url) else "https://") + url
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        host = None
    if not host or parts.scheme.lower() not in ("http", "https") or re.search(r"\s", url):
        raise BrainError("That address doesn't look right. It should be something like http://127.0.0.1:1234.")
    path = re.sub(r"/(?:chat/completions|completions|models)$", "", parts.path.rstrip("/"))
    if not re.search(r"/v\d+\w*(?:/|$)", path):
        path += "/v1"
    netloc = re.sub(r"\blocalhost\b", "127.0.0.1", parts.netloc, flags=re.I)        # Windows tries IPv6 first, slowly
    return urlunsplit((parts.scheme.lower(), netloc, path, "", ""))


def is_local(url: str) -> bool:
    """Whether a server is on this PC or on the home network."""
    host = (urlsplit(url).hostname or "").rstrip(".")
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".localhost", ".home.arpa"))


def _server_name(url: str) -> str:
    parts = urlsplit(url)
    names = dict(PLACES)
    if parts.hostname in ("127.0.0.1", "::1") and parts.port in names:
        return names[parts.port]
    return parts.hostname or "the server"


async def _scan() -> list[BrainInfo]:
    async def ask(port: int, server: str) -> list[BrainInfo]:
        url = f"http://127.0.0.1:{port}/v1"
        async with _client(url, httpx.Timeout(SCAN)) as client:
            reply = await client.get(url + "/models")
            return _models(url, server, reply.json()) if reply.status_code == 200 else []

    jobs = [asyncio.ensure_future(ask(*place)) for place in PLACES]
    done, late = await asyncio.wait(jobs, timeout=SCAN)
    for job in late:
        job.cancel()
    return [brain for job in jobs if job in done and not job.exception() for brain in job.result()]


def _ask_server(url: str, key: str) -> list[BrainInfo]:
    """The models of the server the user chose. Tells what is wrong if it can't."""
    name, headers = _server_name(url), _headers(url, key)

    async def ask() -> list[BrainInfo]:
        async with _client(url, httpx.Timeout(6, connect=1.8)) as client:
            reply = await client.get(url + "/models", headers=headers)
        if reply.status_code != 200:
            said = _complaint(reply.content)
            if reply.status_code in (401, 403) or _BAD_KEY.search(said):
                raise BrainError(f"{name} doesn't accept the key in my settings. Paste it again." if key else f"{name} wants a key.")
            if _BROKE.search(said):
                raise BrainError(f"{name} says that key has no credit left. Top it up there, or pick another brain in my settings.")
            if reply.status_code != 404:
                raise BrainError(f"{name} only answers with an error ({reply.status_code}). Try again in a minute.")
        try:
            return _models(url, name, reply.json()) if reply.status_code == 200 else []
        except ValueError:
            return []

    try:
        return _run(ask())
    except (httpx.HTTPError, httpx.InvalidURL, OSError, UnicodeError) as problem:
        raise _unreachable(name, problem) from None


def _models(url: str, server: str, listing: Any) -> list[BrainInfo]:
    """The models in a server's list that can hold a conversation. Raises nothing, whatever the list looks like."""
    if not isinstance(listing, dict) or not isinstance(listing.get("data"), list):
        return []
    extras = {m.get("model") or m.get("name"): m for m in listing.get("models") or [] if isinstance(m, dict)}
    found = []
    for item in listing["data"]:
        model = item.get("id") if isinstance(item, dict) else None
        if not isinstance(model, str) or not model or _NO_TALKER.search(_spaced(model)):
            continue
        status, build = item.get("status"), item.get("architecture")
        state = status.get("value") if isinstance(status, dict) else None
        takes = build.get("input_modalities") if isinstance(build, dict) else None
        gives = build.get("output_modalities") if isinstance(build, dict) else None
        skills = extras.get(model, {}).get("capabilities")
        if state in ("downloading", "incomplete") or isinstance(gives, list) and gives and "text" not in gives:
            continue
        sight = ("image" in takes if isinstance(takes, list) else
                 True if isinstance(skills, list) and {"multimodal", "vision"} & set(map(str, skills)) else sees(model))
        loaded = state == "loaded" if state else item.get("owned_by") == "llamacpp"
        found.append(BrainInfo(url, model, label_of(model), server, sight, loaded))
    return found


def _spaced(model: str) -> str:
    return re.sub(r"[^a-z0-9.]+", " ", model.lower())


_NO_TALKER = re.compile(
    r"embed|\brerank|\bbge\b|\be5\b|\bgte\b|\bcolbert\b|whisper|\btts\b|\bstt\b|speech|\baudio\b|kokoro|parakeet|\bpiper\b|orpheus"
    r"|\bbark\b|transcri|realtime|stable ?diffusion|\bsdxl\b|\bsd ?[123]\b|\bflux|dall e|\bimage\b|imagen|\bsora\b|\bveo\b"
    r"|\bwan ?2|moderation|\bguard\b|shieldgemma|\bmmproj\b|\bclip\b|\blive\b|deep research|robotics|antigravity|\bcodex\b|\bcyber\b|\bocr\b"
    r"|computer use|nano banana|lyria|\bsafeguard\b|^groq compound|\bbabbage\b|\bdavinci\b")
_SEER = re.compile(
    r"\bvl\b|vision|visual|multimodal|llava|pixtral|minicpm ?[vo]\b|internvl|moondream|smolvlm|idefics|paligemma|molmo|cogvlm"
    r"|\bglm ?4\.\d ?v|\bglm ?[5-9]|qwen ?3\.[5-9]|qwen ?[4-9]|gemma ?3n|gemma ?(?:[4-9]|[1-9]\d)|llama ?[4-9]\b"
    r"|mistral (?:small|medium|large) ?(?:3\.[1-9]|[4-9]|latest)|magistral|ministral ?[3-9]|phi ?4 (?:multimodal|reasoning vision)|\bovis"
    r"|\bui tars|\bholo|\bgui\b|gpt ?4o|gpt ?4\.1|gpt ?[5-9]|\bo[134]\b|claude|gemini|grok ?[4-9]")


def sees(model: str) -> bool:
    """A guess from the name whether a model takes pictures. If it's wrong, the server will say so."""
    name = _spaced(model)
    if re.search(r"gemma ?3(?!n)", name):
        return not re.search(r"\b(?:1b|270m)\b", name)      # the two smallest are blind
    return bool(_SEER.search(name))


def _size(model: str) -> float:
    """Billions of parameters, or 0 when the name doesn't tell."""
    name = _spaced(model)
    if several := re.search(r"\b(\d+)x(\d+(?:\.\d+)?)b\b", name):
        return float(several[1]) * float(several[2])
    if one := re.search(r"(?<![\w.])e?(\d+(?:\.\d+)?)b\b", name):
        return float(one[1])
    small = re.search(r"(?<![\w.])(\d+)m\b", name)
    return float(small[1]) / 1000 if small else 0.0


def _rank(brain: BrainInfo) -> tuple:
    size = _size(brain.model)
    fit = 1 if not size else 0 if 4 <= size <= 14 else 2 if size > 14 else 3
    qwen = re.search(r"qwen ?(\d+(?:\.\d+)?)", _spaced(brain.model))
    return not brain.can_see, fit, not brain.loaded, -float(qwen[1]) if qwen else 0.0, abs(size - 9)


def label_of(model: str) -> str:
    """ "unsloth/Qwen3.5-9B-GGUF:Q4_K_M" -> "Qwen3.5 9B" """
    name, _, tag = re.split(r"[\\/]", model.strip())[-1].partition(":")
    if re.match(r"e?\d+(?:\.\d+)?[bm]\b", tag, re.I):       # Ollama puts the size behind the colon
        name += "-" + tag
    words = []
    for word in re.split(r"[-_\s]+", re.sub(r"\.gguf$", "", name, flags=re.I)):
        if words and re.fullmatch(r"gguf|mlx|awq|gptq|exl\d|ud|i\d|i?q\d.*|b?f(?:p)?(?:16|32|8)|\d+bit|\d{5}|of", word, re.I):
            break
        if re.fullmatch(r"instruct|it|chat|latest|a\d+b|\d{4}|", word, re.I):
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?[bm]|vl|gpt|oss|glm|ui", word, re.I):
            word = word.upper()
        words.append(word[:1].upper() + word[1:])
    return " ".join(words)[:32].strip() or model[:32]


# --- the wire ---

@cache
def _trust() -> ssl.SSLContext:
    context = httpx.create_ssl_context()
    context.load_default_certs()        # what Windows trusts counts too, e.g. a company's own certificate
    return context


@cache
def _no_tls() -> ssl.SSLContext:
    return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)      # for plain http; trusts nothing, takes no time to make


def _client(url: str, timeout: httpx.Timeout) -> httpx.AsyncClient:
    # A proxy that Windows or a VPN has set up can't reach this PC, so it is only for servers elsewhere.
    return httpx.AsyncClient(verify=_trust() if url.startswith("https:") else _no_tls(),
                             trust_env=not is_local(url), timeout=timeout)


def _headers(url: str, key: str) -> dict[str, str]:
    key = key.strip()
    if not key:
        return {}
    if not re.fullmatch(r"[!-~]+", key):
        raise BrainError("The key in my settings has characters in it that can't be right. Paste it again.")
    if url.startswith("http:") and not is_local(url):
        raise BrainError("That address starts with http, so anyone in between could read your key. Use https.")
    return {"Authorization": f"Bearer {key}"}


def _unreachable(server: str, problem: Exception | None = None) -> BrainError:
    if "certificate" in str(problem).lower():
        return BrainError(f"I don't trust the security certificate of {server}, so I won't talk to it.")
    app = server in dict(PLACES).values()
    return BrainError(f"I can't reach my brain. Is {server} open?" if app else
                      f"I can't reach my brain at {server}. Is it running, and is the address right?")


def _run(work: Awaitable[T], interrupted: threading.Event | None = None) -> T:
    """Do one piece of network work, and drop it the moment the user interrupts."""
    async def watch() -> T:
        job = asyncio.ensure_future(work)
        try:
            while not job.done():
                if interrupted is not None and interrupted.is_set():
                    raise Interrupted
                await asyncio.wait([job], timeout=0.025 if interrupted else None)
            return job.result()
        finally:
            if not job.done():
                job.cancel()        # hangs up, so the server stops working on it
                await asyncio.wait([job], timeout=0.05)

    # The same loop on every system. asyncio.run would also wait for a name lookup that is stuck.
    loop = asyncio.SelectorEventLoop()
    loop.set_exception_handler(lambda *_: None)
    try:
        return loop.run_until_complete(watch())
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


class _Rejected(Exception):
    """The server said no."""

    def __init__(self, status: int, said: str) -> None:
        super().__init__(status)
        self.status, self.said = status, said


class _Reply:
    """An answer on its way in."""

    def __init__(self) -> None:
        self.text, self.cut, self.ended, self._closing = "", False, False, False
        self.usage: dict[str, Any] = {}

    def take(self, event: Any) -> bool:
        """Add one event. True when the model produced something, even if it was only a thought."""
        if not isinstance(event, dict):
            return False
        if event.get("error"):
            error = event["error"] if isinstance(event["error"], dict) else {"message": str(event["error"])}
            code = error.get("code")
            raise _Rejected(code if isinstance(code, int) else 500, _in_short(error))
        if isinstance(event.get("usage"), dict):
            self.usage = event["usage"]
        choices = event.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        delta = choice.get("delta") or choice.get("message") or {}
        piece = delta.get("content")
        if isinstance(piece, str):
            self.text += piece
            self._closing = self._closing or "}" in piece
        if choice.get("finish_reason"):
            self.ended, self.cut = True, choice["finish_reason"] == "length"
        return bool(piece or delta.get("reasoning_content") or delta.get("reasoning"))

    def complete(self) -> bool:
        """Whether there is a whole JSON object already, so the rest is only chatter. Asks once per closing brace."""
        if not self._closing:
            return False
        self._closing = False
        start = re.split(r"</think(?:ing)?>", self.text)[-1].lstrip().removeprefix("```json").lstrip()
        try:
            return start.startswith("{") and bool(json.JSONDecoder(strict=False).raw_decode(start))
        except (ValueError, RecursionError):
            return False


def _complaint(body: bytes) -> str:
    text = body[:4000].decode("utf-8", "replace")
    try:
        error = json.loads(text)
        error = error[0] if isinstance(error, list) and error else error        # Google wraps it once more
        error = error.get("error", error)
        return _in_short(error) if isinstance(error, dict) else str(error or text)
    except (ValueError, AttributeError):
        return text


def _in_short(error: dict[str, Any]) -> str:
    """What it says, and the word for programs, which is often the only place that says it's about money."""
    return " ".join(str(error[part]) for part in ("message", "code", "type", "status") if error.get(part)) or json.dumps(error)[:400]


# --- asking ---

_KNOBS = {      # what a server may dislike, and how its complaint gives that away
    "tokens": re.compile(r"max_tokens|max_completion_tokens"),
    "temperature": re.compile(r"temperature"),
    "extras": re.compile(r"chat_template_kwargs|cache_prompt|enable_thinking|reasoning|stream_options|include_usage|extra (?:inputs|fields)|unrecognized"
                         r"|unknown (?:name|field|param|arg)|not permitted", re.I),
    "format": re.compile(r"response_format|json_schema|json_object|schema|grammar|json mode|structured", re.I),
    "picture": re.compile(r"image|vision|multimodal|multi-modal|mmproj|picture", re.I),
}


class Brain:
    """A model on a server. Remembers nothing between questions, so every question holds the whole story."""

    remembers = pixels = batches = False

    def __init__(self, info: BrainInfo, key: str = "") -> None:
        self.info, self.label, self.can_see = info, info.label, info.can_see
        self._headers = {"Content-Type": "application/json", **_headers(info.url, key)}
        self._local = is_local(info.url)
        self._ours = f"Is {info.server} still running?" if self._local else "Try again in a moment."
        self._format = "json_schema"        # then "json_object", then "none"
        self._proven = False                # the server has taken a question in this format
        self._extras = self._local
        self._temperature = True
        self._count = "max_tokens"          # what the newest OpenAI models call it is different
        self._room = 1                      # models that insist on thinking need more

    def answer(self, messages: list[dict[str, Any]], schema: dict[str, Any], interrupted: threading.Event,
               max_tokens: int = 500) -> dict[str, Any]:
        """One JSON answer. Raises Interrupted within 0.1 s of the event being set, or BrainError."""
        text, cut = self._ask(messages, schema, interrupted, max_tokens)
        found = find_object(text)
        if found is None:
            raise BadAnswer(text, cut)
        return found

    def warm_up(self, interrupted: threading.Event) -> None:
        """Have the model loaded and the standing instructions read while the user is still talking."""
        messages = [{"role": "system", "content": prompts.system(self.can_see)}, {"role": "user", "content": "Ready?"}]
        try:
            self._ask(messages, None, interrupted, 1)
        except (Interrupted, BrainError):
            pass

    def forget(self) -> None:
        """Nothing to forget."""

    def close(self) -> None:
        """Nothing to close: every question has its own connection."""

    def _used(self, usage: dict[str, Any]) -> None:
        """What the server says a question took. At home nobody counts."""

    def _ask(self, messages: list[dict[str, Any]], schema: dict[str, Any] | None, interrupted: threading.Event,
             max_tokens: int, on_piece: Callable[[str], None] | None = None) -> tuple[str, bool]:
        """The whole answer, and whether it was cut off. on_piece gets it while it is being written."""
        began, before, told = time.monotonic(), self._knobs(), []
        until = began + FIRST_TOKEN

        def tell(piece: str) -> None:
            told.append(1)
            on_piece(piece)
        while True:
            if not self.can_see:
                messages = [_without_pictures(m) for m in messages]
            body = json.dumps(self._body(messages, schema, max_tokens)).encode()
            pictures = b'"image_url"' in body
            try:
                text, cut = _run(self._stream(body, until, on_piece and tell), interrupted)
            except _Rejected as no:
                if told:                        # half of it may have been done already, so never from the start again
                    raise self._explain(no) from None
                if no.status in (429, 503) and not _BROKE.search(no.said) and time.monotonic() < min(until, began + (FIRST_TOKEN if no.status == 503 and self._local else BUSY)):
                    if interrupted.wait(1.0):       # busy, or still loading the model
                        raise Interrupted from None
                    continue
                if self._adjust(no, pictures, schema is not None):
                    log.info("%s refused the question (%d), trying it another way", self.info.server, no.status)
                    continue
                self._knobs(before)     # nothing helped, so nothing was learned
                raise self._explain(no) from None
            self._proven = self._proven or schema is not None
            if schema and cut and not text.strip() and self._room == 1:
                self._room = 6          # it used up everything for thinking
                continue
            log.info("%s answered in %.1f s, %d characters", self.info.server, time.monotonic() - began, len(text))
            return text, cut

    def _body(self, messages: list[dict[str, Any]], schema: dict[str, Any] | None, max_tokens: int) -> dict[str, Any]:
        body: dict[str, Any] = {"model": self.info.model, "messages": messages, "stream": True,
                                self._count: max_tokens * self._room}
        if self._temperature:
            body["temperature"] = 0.2
        if schema and self._format == "json_schema":
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        elif schema and self._format == "json_object":
            body["response_format"] = {"type": "json_object"}
        if self._extras:
            body |= {"chat_template_kwargs": {"enable_thinking": False}, "cache_prompt": True}
            if self.info.server == "Ollama":
                body["reasoning_effort"] = "none"       # its own way of saying the same
        return body

    async def _stream(self, body: bytes, until: float, on_piece: Callable[[str], None] | None = None) -> tuple[str, bool]:
        """Send one question and collect the answer: the text, and whether it was cut off."""
        loop, reply, started = asyncio.get_running_loop(), _Reply(), False
        name, url = self.info.server, self.info.url
        try:
            async with asyncio.timeout(max(until - time.monotonic(), 0.1)) as clock:
                async with _client(url, httpx.Timeout(None, connect=CONNECT)) as client, \
                        client.stream("POST", url + "/chat/completions", content=body, headers=self._headers) as answer:
                    if answer.status_code != 200:
                        raise _Rejected(answer.status_code, _complaint(await answer.aread()))
                    if "event-stream" not in answer.headers.get("content-type", ""):
                        whole = await answer.aread()        # this one doesn't stream
                        reply.take(_json(whole))
                        on_piece and reply.text and on_piece(reply.text[:LONGEST])
                        self._used(reply.usage)
                        return reply.text[:LONGEST], reply.cut
                    rest = b""
                    async for chunk in answer.aiter_bytes():
                        *lines, rest = (rest + chunk).split(b"\n")
                        before = len(reply.text)
                        for line in lines:
                            kind, _, data = line.strip().partition(b":")
                            if data.strip() == b"[DONE]":
                                on_piece and reply.text[before:] and on_piece(reply.text[before:])
                                self._used(reply.usage)
                                return reply.text, reply.cut
                            if kind == b"data" and reply.take(_json(data)) or \
                                    kind == b"error" and reply.take({"error": _json(data) or "error"}):
                                started = True
                                clock.reschedule(loop.time() + NEXT_TOKEN)
                        if on_piece and len(reply.text) > before:
                            on_piece(reply.text[before:])
                        elif not on_piece and reply.complete():
                            return reply.text, False
                        if len(reply.text) > LONGEST:
                            return reply.text[:LONGEST], True
                    if not reply.ended:
                        raise Hiccup(f"I lost my brain in the middle of a thought. {self._ours}")
                    self._used(reply.usage)
                    return reply.text, reply.cut
        except TimeoutError:
            if started:
                raise Hiccup("My brain stopped in the middle of a sentence. " + (f"If it keeps doing that, restart {name}." if self._local else "Try again.")) from None
            raise BrainError("My brain took more than three minutes to answer, so I gave up. "
                             + ("The model may be too big for this PC." if self._local else "Try again, or pick a quicker model.")) from None
        except (httpx.ConnectError, httpx.ConnectTimeout) as problem:
            raise _unreachable(name, problem) from None
        except httpx.HTTPError:
            raise Hiccup(f"I lost my brain in the middle of a thought. {self._ours}") from None
        except (httpx.InvalidURL, UnicodeError, OSError):
            raise BrainError("Something is wrong with the address of my brain. Have a look in my settings.") from None

    # --- getting along with servers that are picky ---

    def _knobs(self, old: tuple | None = None) -> tuple:
        if old:
            self.can_see, self._format, self._extras, self._temperature, self._count = old
        return self.can_see, self._format, self._extras, self._temperature, self._count

    def _adjust(self, no: _Rejected, pictures: bool, formatted: bool) -> bool:
        """Change the one thing the server most likely didn't like. False when there is nothing left to change."""
        if no.status not in (400, 415, 422, 500, 501) or _TOO_LONG.search(no.said):
            return False
        left = {"tokens": self._count == "max_tokens", "temperature": self._temperature, "extras": self._extras,
                "format": formatted and self._format != "none", "picture": pictures}
        blamed = next((knob for knob, sign in _KNOBS.items() if left[knob] and sign.search(no.said)), None)
        if blamed is None:
            if no.status >= 500:
                return False
            order = ("picture", "format", "extras") if self._proven else ("format", "extras", "picture")
            blamed = next((knob for knob in order if left[knob]), None)
            if blamed == "picture" and not self._proven:
                self._format, self._extras = "json_schema", self._local     # they weren't the problem after all
        if blamed == "tokens":
            self._count = "max_completion_tokens"
        elif blamed == "temperature":
            self._temperature = False
        elif blamed == "extras":
            self._extras = False
        elif blamed == "format":
            self._format = "json_object" if self._format == "json_schema" else "none"
        elif blamed == "picture":
            self.can_see = False
        return blamed is not None

    def _explain(self, no: _Rejected) -> BrainError:
        """A server's complaint in words that help. The complaint itself only goes to the debug log."""
        log.warning("%s says no: %d", self.info.server, no.status)
        log.debug("in its own words: %s", self._hide_key(no.said))
        name, said = self.info.server, no.said
        if _BROKE.search(said):
            return BrainError(f"{name} says that key has no credit left. Top it up there, or pick another brain in my settings.")
        if _TOO_LONG.search(said):
            return TooMuch(f"This is too much for my brain's memory. Give the model a bigger context in {name}, 8192 or more.")
        if no.status in (401, 403) or no.status == 400 and _BAD_KEY.search(said):
            return BrainError(f"{name} doesn't accept my key. Check it in my settings.")
        if no.status == 404 or re.search(r"model.{0,80}(?:not found|not exist|unknown|invalid)", said, re.I):
            return BrainError(f"{name} doesn't have {self.label} any more. Pick another brain in my settings.")
        if no.status == 429:
            return BrainError(f"{name} says that's all your key may do for now. Give it a minute, then try again.")
        if re.search(r"memory|alloc|vram|cuda|failed to load|unable to load|could not load", said, re.I) or no.status == 503:
            return BrainError(f"{name} couldn't load {self.label}. If a game is running it may be using the whole graphics card." if self._local
                              else f"{name} has too much to do right now. Try again in a moment.")
        return BrainError(f"{name} couldn't answer (error {no.status}). " + ("Try again, or restart it." if self._local else "Try again in a moment, or pick another model."))

    def _hide_key(self, text: str) -> str:
        key = self._headers.get("Authorization", "").removeprefix("Bearer ")
        return text.replace(key, "(key)") if key else text


_BROKE = re.compile(r"insufficient[_ ](?:quota|credits?|balance|funds)|out of credits?|credit balance|billing hard limit|payment required|requires (?:more|at least).{0,20}credits|no credits", re.I)
_BAD_KEY = re.compile(r"\b(?:invalid|incorrect|wrong|bad|expired|missing|no)\b.{0,40}\b(?:api[ _-]?key|credentials?|token)\b|\b(?:api[ _-]?key|credentials?|token)\b.{0,60}\b(?:invalid|incorrect|not valid|expired"
                      r"|not found|missing|not accepted|rejected)\b|unauthori[sz]ed|unauthenticated|invalid_api_key", re.I)
_TOO_LONG = re.compile(r"context (?:size|length|window)|exceed\w*.{0,30}context|context.{0,30}exceed|too many tokens|maximum context"
                       r"|prompt is too long|n_ctx", re.I)


def _json(data: bytes) -> Any:
    try:
        return json.loads(data)
    except ValueError:
        return None


def _without_pictures(message: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(message["content"], list):
        return message
    texts = [part["text"] for part in message["content"] if part.get("type") == "text"]
    return message | {"content": "\n\n".join(texts)}
