"""The Claude brain: talks to the user's own Claude Code, the way any script would.

Claude Code stays exactly as Anthropic ships it and takes care of its own sign-in. We only start it, hand
it a question with a picture, and read what it answers. It runs without settings or files, and with two of its
tools: it can search the web, and read a page there once we have looked at the address. So all it can do is
look things up and talk. One process is one conversation; that is how it remembers what it has already seen.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import clock, config
from ..contracts import BrainError, Interrupted
from ..usage import LIMITS
from . import prompts
from .actions import BadAnswer, Forgotten, Hiccup, find_object

log = logging.getLogger("sky.brain")

QUIET = 90.0            # seconds without a sign of life before we give up on an answer
ENDLESS = 300.0         # and with signs of life
RETRYING = 40.0         # how long Claude Code may keep trying to get through before the user hears about it
LEFTOVERS = 3.0         # how long an interrupted answer may take to wind down
PICTURES = 30           # after this many a new conversation starts with a recap
BIG, DRAG = 16_000, 4_000   # so it does once this many tokens have cost this much, just by being read again every time
STALE = 280.0           # seconds after which Anthropic has forgotten a conversation, and reading it again costs the full price
FOUND = 500             # addresses from searches it keeps
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOT_INSTALLED = "I can't find Claude Code on this PC. Install it, or pick a local brain in my settings."
NOT_SIGNED_IN = "Claude Code isn't signed in. Open my settings and sign in, then try again."


# --- finding it ---

def find_claude(settings: Any) -> str | None:
    """The claude program, or None. Only the real one: npm's claude.cmd would put a command line in between, the
    Claude desktop app has a claude.exe too, and anything could be lying in the working folder."""
    windows = sys.platform == "win32"
    name = "claude.exe" if windows else "claude"
    folders = [Path(entry.strip('"')) for entry in os.environ.get("PATH", "").split(os.pathsep)
               if entry and not re.search("WindowsApps|AnthropicClaude", entry, re.I)]
    places = [Path(settings.claude_path)] if settings.claude_path.strip() else []
    places += [folder / name for folder in folders]
    places.append(Path(os.path.expanduser("~")) / ".local" / "bin" / name)
    if windows and (local := os.environ.get("LOCALAPPDATA")):
        winget = Path(local) / "Microsoft" / "WinGet"
        places.append(winget / "Links" / name)
        try:
            places += sorted((winget / "Packages").glob(f"Anthropic.ClaudeCode_*/{name}"))
        except OSError:
            pass
    for place in places:
        if place.is_absolute() and (not windows or place.suffix.lower() == ".exe") and os.path.isfile(place) \
                and os.access(place, os.X_OK):
            return str(place)
    return None


def sign_in_state(program: str) -> tuple[bool | None, str]:
    """Whether Claude Code is signed in, and in what way: a plan like "max", "api", or "" when it doesn't say.
    None when it won't tell; then the first question will show. Its answer also has the user's e-mail
    address in it, which is nobody's business: it goes no further than this function."""
    try:
        said = subprocess.run([program, "auth", "status", "--json"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=15, cwd=_folder(), env=_environment(),
                              creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None, ""
    state = find_object(said.decode("utf-8", "replace")) or {}
    if not isinstance(state.get("loggedIn"), bool):
        return None, ""
    plan = state.get("subscriptionType")
    if isinstance(plan, str) and plan:
        return state["loggedIn"], plan
    return state["loggedIn"], "" if state.get("authMethod") in (None, "claude.ai", "oauth_token") else "api"


def pays_per_use() -> str:
    """What in this PC's environment makes Claude Code bill an account per use, whatever plan it is signed in with, or ""."""
    names = {name.upper() for name, value in os.environ.items() if value}
    return next((name for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") if name in names),
                next((name for name in sorted(names) if name.startswith("CLAUDE_CODE_USE_")), ""))


def look_at_plan(program: str, books: Any) -> None:
    """Have it written down how full the plan's limits are. Claude Code asks for that itself and no model is involved, so it
    costs nothing but a second or two."""
    process = _Process([program, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--tools=",
                        "--strict-mcp-config", "--setting-sources=", "--no-session-persistence", "--disable-slash-commands"], books)
    try:
        process.ask_plan()
        process.told.wait(12)
    finally:
        process.kill()


def _limits(said: dict[str, Any]) -> tuple[dict[str, tuple[float, float]], float]:
    """How full the limits are, in percent, and when they start over. And how finely it was told: 0 when it may be old.
    A limit that nothing was taken from yet has no time."""
    found, step = {}, .1
    for name in LIMITS:
        limit = said.get(name) or {}
        used, resets = limit.get("utilization_precise"), limit.get("resets_at") or limit.get("resetsAt") or 0
        if used is None:
            used, step = limit.get("utilization") or 0, 1.0
        if isinstance(resets, str):
            resets = datetime.fromisoformat(resets.replace("Z", "+00:00")).timestamp()
        found[name] = (float(used), float(resets))
    return found, step if "model_scoped" in said else 0


def _folder() -> Path:
    """An empty folder of our own to run it in, so it finds nothing to read."""
    folder = config.HOME / "claude"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _environment() -> dict[str, str]:
    """Ours as it is, because how it signs in is between Claude Code and the user. Only without what would make it believe that
    it was started from inside another Claude Code, and with two things that save some tokens: our questions are seconds apart, so
    nothing has to be remembered for an hour, which costs more."""
    kept = {name: value for name, value in os.environ.items() if name.upper() != "CLAUDECODE"}
    return kept | {"FORCE_PROMPT_CACHING_5M": "1", "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION": "false"}


# --- the program ---

_running: "weakref.WeakSet[_Process]" = weakref.WeakSet()


class _Process:
    """One running Claude Code. Starting it, writing to it and reading from it each have a thread of their
    own, so whoever talks to it never waits on a pipe."""

    def __init__(self, command: list[str], books: Any = None, gate: Callable[[str], str] | None = None) -> None:
        """books, if there are any, hear of every bill (paid) and of how full the plan is (saw). gate gets the address of a page it
        wants to read, and says why not, or ""."""
        self.told = threading.Event()           # it has said how full the plan is, or that it can't
        self._books, self._cost, self._gate = books, 0.0, gate
        self.events: queue.SimpleQueue[tuple[int, dict[str, Any]] | None] = queue.SimpleQueue()   # None: it has ended
        self.ended = threading.Event()
        self.sent = self.finished = 0           # questions asked, answers completed
        self.interrupted_at = 0.0
        self.last_words = ""                    # the end of what it wrote to stderr
        self._lines: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        self._proc: subprocess.Popen[bytes] | None = None
        self._unwanted = False
        self._lock = threading.Lock()
        _running.add(self)
        threading.Thread(target=self._run, args=(command,), name="claude", daemon=True).start()

    @property
    def busy(self) -> bool:
        return self.sent > self.finished and not self.ended.is_set()

    def ask(self, content: list[dict[str, Any]]) -> int:
        """Send a question. Returns its number; events with a lower one belong to an earlier question."""
        self.sent = self.finished + 1
        self._send({"type": "user", "message": {"role": "user", "content": content},
                    "parent_tool_use_id": None, "session_id": "default"})
        return self.sent

    def ask_plan(self) -> None:
        """Have it say how full the plan's limits are. The answer goes into the books."""
        self._send({"type": "control_request", "request_id": "plan", "request": {"subtype": "get_usage", "skip_behaviors": True}})

    def interrupt(self) -> None:
        """Tell it to drop the current answer. If it doesn't in time it is ended, so it can't go on using the plan."""
        number, self.interrupted_at = self.sent, time.monotonic()
        self._send({"type": "control_request", "request_id": f"stop-{number}", "request": {"subtype": "interrupt"}})
        timer = threading.Timer(LEFTOVERS, lambda: self.finished < number and self.kill())
        timer.daemon = True
        timer.start()

    def kill(self) -> None:
        """End it and everything it started, now. It keeps no files open that could suffer from that."""
        with self._lock:
            self._unwanted = True
            proc = self._proc
        if proc is None:
            return
        if sys.platform != "win32":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        elif proc.poll() is None:
            tool = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
            try:
                subprocess.run([tool, "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            proc.kill()
        except OSError:
            pass

    def _send(self, message: dict[str, Any]) -> None:
        self._lines.put(json.dumps(message).encode("ascii") + b"\n")

    def _run(self, command: list[str]) -> None:
        try:
            proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    cwd=_folder(), env=_environment(), creationflags=NO_WINDOW, start_new_session=True)
        except (OSError, ValueError) as error:
            self.last_words = f"it wouldn't start ({type(error).__name__})"
            self._end()
            return
        with self._lock:
            self._proc = proc
        if self._unwanted:
            self.kill()
        readers = [threading.Thread(target=work, args=(proc,), daemon=True) for work in (self._read, self._drain)]
        for thread in [*readers, threading.Thread(target=self._write, args=(proc,), daemon=True)]:
            thread.start()
        proc.wait()
        for thread in readers:
            thread.join(1.0)        # a program it started may still hold the pipe; that one doesn't matter
        self._lines.put(None)
        self._end()

    def _end(self) -> None:
        self.ended.set()
        self.events.put(None)

    def _write(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            while (line := self._lines.get()) is not None:
                proc.stdin.write(line)
                proc.stdin.flush()
            proc.stdin.close()
        except (OSError, ValueError):
            pass

    def _read(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            with proc.stdout as lines:
                for line in lines:
                    try:
                        event = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(event, dict) and event.get("type") == "control_request":
                        self._permit(event)
                    elif isinstance(event, dict):
                        number = self.finished + 1
                        if event.get("type") == "result":
                            self.finished = number
                        self._keep_books(event)
                        self.events.put((number, event))
        except (OSError, ValueError):
            pass

    def _permit(self, event: dict[str, Any]) -> None:
        """It wants to use a tool and asks whether it may. A search needs no permission, so this is about one page."""
        wish, why = event.get("request") or {}, "There is no such tool here."
        given = wish.get("input") if isinstance(wish.get("input"), dict) else {}
        if wish.get("subtype") == "can_use_tool" and wish.get("tool_name") == "WebFetch" and self._gate:
            try:
                why = self._gate(str(given.get("url", "")))
            except Exception as error:
                log.error("couldn't judge an address: %s", type(error).__name__)
                why = "That address couldn't be checked."
        self._send({"type": "control_response", "response": {"subtype": "success", "request_id": event.get("request_id"), "response":
                    {"behavior": "deny", "message": why} if why else {"behavior": "allow", "updatedInput": given}}})

    def _keep_books(self, event: dict[str, Any]) -> None:
        """What it cost and how full the plan is. Here, because a bill also comes when nobody waits for the answer any more."""
        try:
            kind = event.get("type")
            if kind == "result" and self._books:
                total = event.get("total_cost_usd")         # of everything this process has done so far
                total = float(total) if isinstance(total, (int, float)) else self._cost
                cost, self._cost = max(total - self._cost, 0.0), total
                new, _again, out = _tokens(event.get("usage"))
                if new + out:
                    self._books.paid(new + out, cost)
            elif kind == "rate_limit_event" and self._books:
                if windows := (event.get("rate_limit_info") or {}).get("unifiedWindows"):
                    found, _step = _limits(windows)
                    self._books.saw({name: (used * 100, resets) for name, (used, resets) in found.items()})
            elif kind == "control_response" and (event.get("response") or {}).get("request_id") == "plan":
                said = (event["response"].get("response") or {}).get("rate_limits")
                log.info("the plan: %s", "%.1f%% of 5 hours, %.1f%% of a week" % tuple(used for used, _r in _limits(said)[0].values())
                         if said else "it won't say how full it is")
                if said and self._books:
                    self._books.saw(*_limits(said))
                self.told.set()
        except Exception as error:                          # the shape of all this may change, and it isn't worth an answer
            log.info("couldn't make sense of the bill: %s", type(error).__name__)

    def _drain(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            with proc.stderr as lines:
                for line in lines:
                    self.last_words = (self.last_words + line.decode("utf-8", "replace"))[-2000:]
        except (OSError, ValueError):
            pass


def _tokens(usage: Any) -> tuple[int, int, int]:
    """Tokens that were new, only read again, and written."""
    def number(name: str) -> int:
        value = usage.get(name) if isinstance(usage, dict) else 0
        return value if isinstance(value, int) else 0
    return number("input_tokens") + number("cache_creation_input_tokens"), number("cache_read_input_tokens"), number("output_tokens")


@atexit.register
def _stop_all() -> None:
    for process in list(_running):
        process.kill()


class _Gone(Exception):
    """It had ended before it even saw the question."""


# --- the brain ---

class ClaudeBrain:
    """One conversation with Claude at a time. Used from one thread; close() and forget() may come from others."""

    remembers = pixels = batches = streams = True

    def __init__(self, program: str | list[str], model: str = "sonnet", can_see: bool = True, books: Any = None) -> None:
        self.label = f"Claude {model.capitalize()}"
        self.can_see = can_see
        self._command = [*([program] if isinstance(program, str) else program), "-p", "--input-format", "stream-json",
                         "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                         f"--system-prompt={prompts.system(can_see, batches=True)}", "--tools=WebSearch,WebFetch",
                         "--allowedTools=WebSearch", "--permission-prompt-tool=stdio", "--strict-mcp-config",
                         "--setting-sources=", "--no-session-persistence", "--disable-slash-commands",
                         f"--model={model}", "--effort=low"]
        self._process: _Process | None = None
        self._spare: _Process | None = None     # the next conversation, already waiting
        self._books, self._looked = books, 0.0
        self.on_look: Callable[[str, bool], None] = lambda what, page: None     # it is looking something up, or reading a page
        self.may_read: Callable[[str], str] = lambda url: "Nobody asked for that."      # why it may not, or ""
        self.found: dict[str, None] = {}        # the addresses its searches came up with
        self._pictures = 0
        self.size = 0                           # tokens in the conversation
        self._rounds: list[tuple[int, int, int]] = []       # what each part of the last answer took; one more for everything it looked up
        self.spent = 0                          # tokens used so far, without what was only read again
        self._billed = False                    # whether the last answer is paid for
        self._drag, self._heard = 0.0, 0.0
        self._limit: dict[str, Any] = {}        # the last thing it said about the plan's limits
        self._lock = threading.Lock()

    def answer(self, messages: list[dict[str, Any]], schema: dict[str, Any] | None, interrupted: threading.Event,
               max_tokens: int = 500) -> dict[str, Any]:
        """One JSON answer. Raises Interrupted within 0.1 s of the event being set, or BrainError. The schema and
        max_tokens are for servers that enforce them."""
        text = "".join(self.stream(messages, interrupted))
        found = find_object(text)
        if found is None:
            raise BadAnswer(text)
        return found

    def stream(self, messages: list[dict[str, Any]], interrupted: threading.Event) -> Iterator[str]:
        """The answer piece by piece, while Claude is still writing it, and "" once it is complete. Whoever has heard
        enough closes it. It raises the same as answer().

        With a recap in front, the messages start a new conversation. Without one they go on with the last, and
        Forgotten says that there is none any more.
        """
        while not self._lock.acquire(timeout=0.02):
            if interrupted.is_set():
                raise Interrupted
        try:
            yield from self._turn(messages, interrupted)
        finally:
            self._lock.release()

    @property
    def fresh(self) -> bool:
        """Whether the next question should start a new conversation: there is none, or it would cost more to go on."""
        process = self._process
        return (process is None or process.ended.is_set() or not process.sent or self._pictures >= PICTURES
                or self.size > BIG and self._drag > DRAG or self.size > BIG / 2 and time.monotonic() - self._heard > STALE)

    def warm_up(self, interrupted: threading.Event) -> None:
        """Start the program while the user is still talking. That asks nothing, so it costs nothing."""
        if not interrupted.is_set() and self._lock.acquire(blocking=False):
            try:
                self._ready(interrupted, self.fresh)
            except Interrupted:
                pass
            finally:
                self._lock.release()

    def look_at_plan(self) -> None:
        """Have it written down how full the plan is, some time soon. Costs nothing, and nobody waits for it."""
        process = self._process
        if process and not process.ended.is_set() and time.monotonic() - self._looked > 60:
            self._looked = time.monotonic()
            process.ask_plan()

    def forget(self) -> None:
        """Start a new conversation next time."""
        if process := self._let_go():
            threading.Thread(target=process.kill, daemon=True).start()

    def close(self) -> None:
        """End the program and everything it started. The brain can still be used, it starts a new one then."""
        spare, self._spare = self._spare, None
        for process in filter(None, (self._let_go(), spare)):
            process.kill()

    def _let_go(self) -> _Process | None:
        process, self._process, self._pictures = self._process, None, 0
        self.size, self._drag = 0, 0.0
        return process

    def _ready(self, interrupted: threading.Event, fresh: bool) -> _Process:
        """A process that is waiting for a question. fresh: one that hasn't been asked anything yet."""
        process = self._process
        while process and process.busy:         # still winding down from an answer that was cut short
            if time.monotonic() - process.interrupted_at > LEFTOVERS:
                self._drop(process)
                process = None
            elif interrupted.wait(0.02):
                raise Interrupted
        if process and (process.ended.is_set() or fresh and process.sent):
            self.forget()
            process = None
        if process is None:
            spare, self._spare = self._spare, None
            process = self._process = spare if spare and not spare.ended.is_set() else self._start()
        return process

    def _start(self) -> _Process:
        return _Process(self._command, self._books, lambda url: "" if url in self.found else self.may_read(url))

    def _turn(self, messages: list[dict[str, Any]], interrupted: threading.Event) -> Iterator[str]:
        fresh = messages[0]["role"] == "recap"
        for last_try in (False, True):
            process = self._ready(interrupted, fresh)
            if not fresh and not process.sent:
                raise Forgotten("The conversation is gone.")
            try:
                return (yield from self._exchange(process, _blocks(messages), interrupted))
            except _Gone:
                self._let_go()
                log.info("Claude Code had stopped%s", "" if last_try else ", starting it again")
                if not fresh:
                    raise Forgotten("The conversation is gone.") from None
        raise self._no_start(process.last_words)

    def _exchange(self, process: _Process, content: list[dict[str, Any]], interrupted: threading.Event) -> Iterator[str]:
        """Ask one question and pass on the answer as it comes."""
        if interrupted.is_set():
            raise Interrupted
        number = process.ask(content)
        self._pictures += sum(block["type"] == "image" for block in content)
        began = time.monotonic()
        try:
            yield from self._hear(process, number, interrupted)
        except GeneratorExit:               # they have heard enough. Mostly it has only a word or two left to say
            if not self._billed:
                self._settle_up(process, number, began)
            if process.finished < number and not process.ended.is_set():
                process.interrupt()
            raise

    def _hear(self, process: _Process, number: int, interrupted: threading.Event) -> Iterator[str]:
        began = heard = time.monotonic()
        first, passed = 0.0, ""                 # when it began, and what of this message was passed on already
        said, trouble, failed, retrying, silent = "", "", False, 0.0, True
        self._rounds, self._billed = [], False
        while True:
            if interrupted.is_set():
                process.interrupt()
                raise Interrupted
            try:
                item = process.events.get(timeout=0.02)
            except queue.Empty:
                now = time.monotonic()
                if now - heard > QUIET:
                    self._drop(process)
                    raise Hiccup("Claude went quiet in the middle of an answer. Try again in a moment.") from None
                if retrying and now - retrying > RETRYING:
                    self._drop(process)
                    raise self._explain(trouble, None, "") from None
                item = (0, {})
            if time.monotonic() - began > ENDLESS:
                self._drop(process)
                raise BrainError("Claude took more than five minutes for one answer, so I gave up on it. Try again.")
            if item is None:
                if silent:
                    raise _Gone
                self._let_go()
                raise Hiccup("Claude Code stopped in the middle of a thought. If it keeps doing that, open it once "
                             "and see if it still works.")
            if item[0] < number:
                if item[0] and item[1].get("type") == "result":
                    self._add(item[1].get("usage"))
                continue                # leftovers of an answer nobody is waiting for any more
            event, kind, heard, silent = item[1], item[1].get("type"), time.monotonic(), False
            if kind == "stream_event":
                retrying = 0.0
                what = event.get("event") if isinstance(event.get("event"), dict) else {}
                part = what.get("delta") or what.get("content_block") or {}
                if what.get("type") == "message_start":     # the first, or one more after it has looked something up
                    if passed and not passed.endswith("\n"):
                        yield "\n"
                    said = passed = ""
                    self._rounds.append(_tokens((what.get("message") or {}).get("usage")))
                elif what.get("type") == "content_block_delta" and part.get("type") == "text_delta" and part.get("text"):
                    first, passed = first or heard, passed + str(part["text"])
                    yield str(part["text"])
                elif what.get("type") == "message_delta" and part.get("stop_reason"):
                    if self._rounds:
                        self._rounds[-1] = (*self._rounds[-1][:2], _tokens(what.get("usage"))[2])
                    if first and part["stop_reason"] != "tool_use":
                        yield ""            # what follows is only the bill
            elif kind == "user":
                self._find(event)
            elif kind == "assistant":
                self._looks(event)
                said += _text(event)
                if event.get("error"):
                    trouble, failed = str(event["error"]), True
                elif len(said) > len(passed) and said.startswith(passed):       # not all of it came in pieces
                    first, more, passed = first or heard, said[len(passed):], said
                    yield more
            elif kind == "system" and event.get("subtype") == "api_retry":
                trouble, retrying = str(event.get("error") or "network"), retrying or heard
                if trouble == "authentication_failed":
                    self._drop(process)
                    raise self._explain(trouble, 401, "")
            elif kind == "rate_limit_event" and isinstance(event.get("rate_limit_info"), dict):
                self._limit = event["rate_limit_info"]
            elif kind == "result":
                text = event.get("result") if isinstance(event.get("result"), str) and event["result"].strip() else said
                if (event.get("is_error") or not text.strip() and event.get("subtype") != "success"
                        or failed and find_object(text) is None):
                    raise self._explain(trouble, event.get("api_error_status"), f"{text} {event.get('errors') or ''}")
                self._count(event.get("usage"), heard - began, first - began if first else 0.0)
                if len(text) > len(passed) and text.startswith(passed):
                    yield text[len(passed):]
                return

    def _looks(self, event: dict[str, Any]) -> None:
        """Say so when it is about to look something up, because that takes a few seconds."""
        message = event.get("message")
        for block in message.get("content") or [] if isinstance(message, dict) and isinstance(message.get("content"), list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use" and isinstance(block.get("input"), dict):
                page = block.get("name") == "WebFetch"
                log.info("Claude %s", "reads a page" if page else "searches the web")
                self.on_look(str(block["input"].get("url" if page else "query", "")), page)

    def _find(self, event: dict[str, Any]) -> None:
        """Keep the addresses a search came up with. Nobody can have put anything into those, so they may be opened as they are."""
        results = event.get("tool_use_result")
        for result in results.get("results") or [] if isinstance(results, dict) else []:
            for page in result.get("content") or [] if isinstance(result, dict) else []:
                if isinstance(page, dict) and isinstance(page.get("url"), str):
                    self.found.pop(page["url"], None)
                    self.found[page["url"]] = None
        while len(self.found) > FOUND:
            del self.found[next(iter(self.found))]

    def _settle_up(self, process: _Process, number: int, began: float) -> None:
        """Nobody needs the rest of the answer. Give it a moment to end by itself, and to say what it cost."""
        end = time.monotonic() + 0.4
        while time.monotonic() < end and not process.ended.is_set():
            try:
                item = process.events.get(timeout=0.02)
            except queue.Empty:
                continue
            if item is None:
                return self._let_go() and None
            if item[0] == number and item[1].get("type") == "result":
                return self._count(item[1].get("usage"), time.monotonic() - began, 0.0)

    def _add(self, usage: Any) -> tuple[int, int, int]:
        """Keep track of what it costs: tokens that were new, only read again, and written."""
        new, again, out = _tokens(usage)
        self.spent += new + out
        self._drag += again / 10            # reading something again costs a tenth
        return new, again, out

    def _count(self, usage: Any, seconds: float, first: float) -> None:
        """Take down the bill, and get the next conversation ready when this one gets too dear."""
        new, again, out = self._add(usage)
        self._billed = True
        # The bill adds up every round, and each of them read the whole conversation. How long that is only the last one says.
        self.size, self._heard = sum(self._rounds[-1]) if len(self._rounds) > 1 else again + new + out, time.monotonic()
        log.info("Claude answered in %.1f s, first word after %.1f s (%d tokens new, %d again, %d out)", seconds, first or seconds,
                 new, again, out)
        if self.fresh and self._spare is None:
            self._spare = self._start()

    def _drop(self, process: _Process) -> None:
        self._let_go()
        threading.Thread(target=process.kill, daemon=True).start()

    # --- what went wrong, in words that help ---

    def _explain(self, trouble: str, status: Any, text: str) -> BrainError:
        log.warning("Claude Code reports a problem: %s %s", trouble or "-", status or "-")
        words = text.lower()
        if trouble == "authentication_failed" or status == 401 or re.search(
                r"/login|not logged in|invalid api key|token (?:has )?(?:expired|been revoked)|authenticat", words):
            self.forget()       # it reads its sign-in when it starts
            return BrainError(NOT_SIGNED_IN)
        if self._limited() and trouble in ("", "rate_limit") or re.search(
                r"(?:usage|session|weekly|opus|sonnet|5-hour) limit|limit reached|hit your .{0,20}limit|out of .{0,20}usage", words):
            when = _when(self._limit.get("resetsAt") or next(iter(re.findall(r"\|(\d{10,13})\b", text)), None), text)
            return BrainError(f"You've used up your Claude plan for now. {when} "
                              "Until then I can think with a local brain, if you pick one in my settings.")
        if status in (429, 503, 529) or trouble in ("rate_limit", "overloaded", "server_error") or "overloaded" in words:
            return BrainError("Claude is swamped right now. Give it a minute, then try again.")
        if trouble == "billing_error" or "credit balance" in words:
            return BrainError("Claude says there is a problem with paying for your account. Have a look at claude.ai.")
        if trouble == "network" or re.search(r"connection|network|unable to connect|enotfound|econn|etimedout|timed out|fetch failed"
                                             r"|getaddrinfo|certificate", words):
            return BrainError("I can't reach Claude. Is the internet working?")
        if re.search(r"too long|too large|context|too many images", words) or status == 413:
            self.forget()       # a fresh conversation with a recap will fit
            return Hiccup("This conversation got too long for Claude. Try again.")
        if status == 404 or re.search(r"model.{0,60}(?:not exist|not found|not available|access)", words):
            return BrainError(f"Your plan doesn't seem to have {self.label}. Pick another one in my settings.")
        if isinstance(status, int) and status >= 500 or trouble == "unknown":
            return Hiccup("Claude had a hiccup. Try again in a moment.")
        return BrainError(f"Claude couldn't answer{f' (error {status})' if status else ''}. Try again in a moment.")

    def _limited(self) -> bool:
        """Whether the plan's limit was reached the last time it said something about that, and still is."""
        resets = self._limit.get("resetsAt")
        return self._limit.get("status") == "rejected" and not (isinstance(resets, (int, float)) and resets < time.time())

    def _no_start(self, last_words: str) -> BrainError:
        log.warning("Claude Code won't start")
        log.debug("its last words: %s", last_words)
        if re.search("unknown option|unknown argument|invalid.*(?:effort|option)", last_words, re.I):
            return BrainError('Your Claude Code is too old for me. Run "claude update" and try again.')
        reason = next((line.strip() for line in last_words.splitlines() if line.strip()), "")[:200]
        return BrainError("Claude Code won't start." + (f" It says: {reason}" if reason else " Open it once and see if it works."))


def _blocks(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Our messages the way Claude Code wants them, all in one turn."""
    blocks: list[dict[str, Any]] = []
    for message in messages:
        content = message["content"]
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
        for part in parts:
            if part["type"] == "image_url":
                kind, _, data = part["image_url"]["url"].partition(";base64,")
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": kind.removeprefix("data:"),
                                                           "data": data}})
            elif part["text"].strip():
                answered = "You answered: " if message["role"] == "assistant" else ""
                blocks.append({"type": "text", "text": answered + part["text"]})
    return blocks


def _text(event: dict[str, Any]) -> str:
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return "".join(str(block.get("text", "")) for block in content or []
                   if isinstance(block, dict) and block.get("type") == "text") if isinstance(content, list) else ""


def _when(stamp: Any, text: str = "") -> str:
    """ "It resets at 3:40 PM." in local time, in Claude's own words, or something vaguer when neither is there."""
    try:
        moment = float(stamp)
        reset = datetime.fromtimestamp(moment / 1000 if moment > 1e11 else moment)
    except (TypeError, ValueError, OverflowError, OSError):
        own = re.search(r"\bresets ((?:at |on |in )?[\w:, ]{2,30})", text)
        return f"It resets {own[1].strip()}." if own else "It resets by itself, usually within a few hours."
    days = (reset.date() - datetime.now().date()).days
    day = "" if days <= 0 else "tomorrow " if days == 1 else f"on {reset:%A} " if days < 7 else f"on {reset:%B} {reset.day} "
    return f"It resets {day}at {clock.time_of(reset)}." if reset > datetime.now() - timedelta(minutes=1) else "It should be back any minute."
