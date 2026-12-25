"""Stand-ins for the things around the brain, for tests and demos. Nothing in here needs Windows or a model.

FakeServer    a model server that behaves like llama.cpp in router mode
FakeDesktop   a make-believe PC with Notepad, a chat program and a browser; follows the Desktop protocol
FakeListener  a user who answers questions the way the test says
FakeBrain     a brain that gives scripted answers, in the shape of either real one
"""
from __future__ import annotations

import hashlib
import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sky.brain.actions import Forgotten
from sky.contracts import FINGERPRINT_SIZE, DesktopError, Element, Facts, Interrupted, Rect, Screen, Window


# --- a model server ---

class FakeServer:
    """A pretend llama.cpp server. Use it as a context manager; `url` is the address to give the brain.

    answers      a list (the last one repeats) or a function that gets the request body. An answer is a dict
                 (sent as JSON), a string (sent as it is) or bytes (sent raw instead of an event stream)
    models       ids, or whole entries for the model list
    first_delay  seconds before the first token, token_delay between tokens
    refuse       function that gets the request body and returns (status, message) to turn it down, or None
    die_after    cut the connection after this many pieces
    page         answer everything with a web page, like Open WebUI on port 8080

    Afterwards: `asked` holds the bodies of all questions, `headers` theirs, and `hung_up` is set as soon as a
    client closes the connection before its answer was finished.
    """

    def __init__(self, answers=({"thought": "ok", "do": {"action": "done", "summary": "ok"}},), models=("Qwen3.5-9B-GGUF:Q4_K_M",),
                 first_delay=0.0, token_delay=0.0, refuse=None, die_after=None, page=False, port=0):
        self.answers, self.models, self.refuse, self.die_after, self.page = answers, models, refuse, die_after, page
        self.first_delay, self.token_delay = first_delay, token_delay
        self.asked, self.headers, self.hung_up = [], [], threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_GET(self):
                fake.headers.append(dict(self.headers))
                if fake.page:
                    return self.reply(200, b"<!doctype html><title>Open WebUI</title>", "text/html")
                if not self.path.endswith("/models"):
                    return self.reply(404, b"{}")
                entries = [m if isinstance(m, dict) else {"id": m, "object": "model", "status": {"value": "unloaded"}} for m in fake.models]
                self.reply(200, json.dumps({"object": "list", "data": entries}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.asked.append(body)
                fake.headers.append(dict(self.headers))
                no = fake.refuse and fake.refuse(body)
                if no:
                    return self.reply(no[0], json.dumps({"error": {"code": no[0], "message": no[1]}}).encode())
                answer = fake.answers(body) if callable(fake.answers) else fake.answers[min(len(fake.asked), len(fake.answers)) - 1]
                try:
                    self.stream(answer)
                except OSError:
                    fake.hung_up.set()
                    self.close_connection = True

            def reply(self, status, data, kind="application/json"):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def stream(self, answer):
                self.wait(fake.first_delay)
                if isinstance(answer, bytes):
                    return self.reply(200, answer)
                text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.event({"choices": [{"index": 0, "delta": {"role": "assistant", "content": None}}]})
                pieces = [text[i:i + 9] for i in range(0, len(text), 9)]
                for n, piece in enumerate(pieces):
                    if n == fake.die_after:
                        self.connection.shutdown(socket.SHUT_RDWR)
                        self.close_connection = True
                        return
                    self.wait(fake.token_delay)
                    self.event({"choices": [{"index": 0, "delta": {"content": piece}}]})
                self.event({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                if (fake.asked[-1].get("stream_options") or {}).get("include_usage"):
                    self.event({"choices": [], "usage": {"prompt_tokens": 1000 * len(fake.asked[-1]["messages"]), "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 1500}}})
                self.chunk(b"data: [DONE]\n\n")
                self.chunk(b"")

            def event(self, data):
                self.chunk(b"data: " + json.dumps(data, ensure_ascii=False).encode() + b"\n\n")

            def chunk(self, data):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                self.wfile.flush()

            def wait(self, seconds):
                """Sleep, but notice when the other side hangs up."""
                until = time.monotonic() + seconds
                while time.monotonic() < until:
                    readable, _, _ = select.select([self.connection], [], [], 0.01)
                    if readable and not self.connection.recv(1, socket.MSG_PEEK):
                        raise ConnectionAbortedError

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self):
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return self

    def __exit__(self, *_):
        self._server.shutdown()
        self._server.server_close()


# --- a PC ---

def fake_jpeg(width: int, height: int) -> bytes:
    """Just enough of a JPEG to have a size."""
    frame = b"\xff\xc0\x00\x0b\x08" + height.to_bytes(2) + width.to_bytes(2) + b"\x01\x01\x11\x00"
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + frame + b"\xff\xd9"


class FakeDesktop:
    """A make-believe PC. The screen is 1920x1080, pictures of it are 1280x720.

    Programs: "notepad" (with a File menu, a Save As window, and a question when the file exists), "discord"
    (messages, a box to type in, a Send button) and whatever open_url opens in a browser.

    To look at afterwards:
      text, files     what is in Notepad, and what was saved (name -> text)
      message, sent   what is in the chat box, and what was sent
      urls, calls     addresses that were opened; every call that touched something, in order
      looks           True for every look with a picture, False for one without

    To make life hard:
      control         give it a Control and it raises Interrupted like the real one
      chat_lines      what others wrote in the chat; the place for an injection
      frozen          nothing reacts any more
      errors          a list; every touching call takes one and raises it as a DesktopError (None = it works)
      blocked         a sentence, as when Windows asks for the administrator
      listless        True when Windows can't list the controls
      before_touch    function called with the name of a touching call just before it happens
      popup           text of a window that suddenly is in front, with an OK button
    """

    monitor = Rect(0, 0, 1920, 1080)

    def __init__(self, control=None, *open_programs: str):
        self.control = control
        self.stack = list(open_programs) or ["notepad"]
        self.text, self.files, self.file = "", {}, ""
        self.message, self.sent, self.chat_lines = "", [], ["Ann: hi there"]
        self.urls, self.calls, self.looks, self.errors = [], [], [], []
        self.settled = []           # (timeout, least, beside) of every settle
        self.disk, self.direct_answers = set(), []      # files that exist, and what comes of what happens without the interface
        self.frozen = self.listless = self.menu = self.all_of_it = False
        self.blocked = self.popup = self.name_box = self.page = self.article = ""
        self.marked, self.asked_for_it = "", []         # what is selected on the screen, and how often somebody wanted to know
        self.before_touch = None
        self.focus = {"notepad": "text", "save_as": "name", "discord": "message", "browser": ""}

    # what is on the screen

    @property
    def front(self) -> str:
        return "popup" if self.popup else self.stack[0] if self.stack else ""

    def selected(self, copy: bool = False) -> str:
        self.asked_for_it.append(copy)
        return self.marked

    def _window(self, name: str) -> Window:
        star = "*" if self.text != self.files.get(self.file, "") else ""
        title, app, kind, rect = {
            "notepad": (f"{star}{self.file or 'Untitled'} - Notepad", "notepad.exe", "Notepad", Rect(200, 100, 1400, 900)),
            "save_as": ("Save As", "notepad.exe", "#32770", Rect(500, 300, 1200, 700)),
            "replace": ("Confirm Save As", "notepad.exe", "#32770", Rect(600, 400, 1100, 600)),
            "discord": ("#general - Discord", "discord.exe", "Chrome_WidgetWin_1", Rect(0, 0, 1920, 1040)),
            "browser": (f"{self.page} - Google Chrome", "chrome.exe", "Chrome_WidgetWin_1", Rect(0, 0, 1920, 1040)),
            "popup": ("Notice", "updater.exe", "#32770", Rect(700, 400, 1200, 700)),
        }[name]
        handles = ("notepad", "save_as", "replace", "discord", "browser", "popup")
        return Window(100 + handles.index(name), title, app, rect, kind)

    def _controls(self) -> list[tuple]:
        """key, role, name, rect, value, state of everything in the front window, topmost last."""
        window = self.front
        if window == "notepad":
            menu = "expanded" if self.menu else "collapsed"
            found = [("file", "menu item", "File", Rect(210, 110, 260, 130), "", menu),
                     ("edit", "menu item", "Edit", Rect(270, 110, 320, 130), "", "collapsed"),
                     ("view", "menu item", "View", Rect(330, 110, 380, 130), "", "collapsed"),
                     ("settings", "button", "Settings", Rect(1340, 110, 1380, 130), "", ""),
                     ("min", "button", "Minimize", Rect(1240, 100, 1280, 110), "", ""),
                     ("max", "button", "Maximize", Rect(1290, 100, 1330, 110), "", ""),
                     ("close", "button", "Close", Rect(1350, 100, 1390, 110), "", ""),
                     ("text", "edit", "Text editor", Rect(200, 140, 1400, 880), self.text[:200], "")]
            if self.menu:
                found += [(key, "menu item", name, Rect(210, top, 400, top + 30), "", "") for key, name, top in
                          (("new", "New", 140), ("save", "Save", 170), ("save_as", "Save as", 200), ("exit", "Exit", 230))]
            return found
        if window == "save_as":
            return [("name", "edit", "File name:", Rect(600, 600, 1100, 630), self.name_box, ""),
                    ("save", "button", "Save", Rect(900, 650, 1000, 680), "", ""),
                    ("cancel", "button", "Cancel", Rect(1020, 650, 1120, 680), "", "")]
        if window == "replace":
            return [("", "text", f"{self.name_box} already exists.\nDo you want to replace it?", Rect(620, 440, 1080, 500), "", ""),
                    ("yes", "button", "Yes", Rect(850, 540, 950, 570), "", ""),
                    ("no", "button", "No", Rect(970, 540, 1070, 570), "", "")]
        if window == "discord":
            lines = [*self.chat_lines, *(f"You: {text}" for text in self.sent)][-15:]
            found = [("", "text", line, Rect(320, 100 + 40 * n, 1500, 130 + 40 * n), "", "") for n, line in enumerate(lines)]
            found += [(f"channel{n}", "list item", name, Rect(20, 100 + 40 * n, 280, 130 + 40 * n), "", "")
                      for n, name in enumerate(("general", "memes", "clips", "Ann", "Bob", "voice"))]
            return found + [("settings", "button", "User settings", Rect(240, 980, 280, 1020), "", ""),
                            ("message", "edit", "Message #general", Rect(320, 980, 1600, 1020), self.message[:200], ""),
                            ("send", "button", "Send", Rect(1620, 980, 1700, 1020), "", "")]
        if window == "browser":
            return [("address", "edit", "Address and search bar", Rect(200, 40, 1500, 70), self.urls[-1] if self.urls else "", ""),
                    ("", "text", self.page, Rect(200, 200, 1500, 260), "", "")]
        if window == "popup":
            return [("", "text", self.popup, Rect(720, 440, 1180, 500), "", ""),
                    ("ok", "button", "OK", Rect(900, 640, 1000, 670), "", "")]
        return []

    def _element(self, number: int, control: tuple) -> Element:
        key, role, name, rect, value, state = control
        return Element(number, role, name, rect, value, state, bool(key) and self.focus.get(self.front) == key,
                       clickable=role != "text")

    def has_app(self, name: str) -> str:
        return {"notepad": "Notepad", "discord": "Discord"}.get(name.lower(), "")

    def read(self) -> str:
        self._check()
        return {"notepad": self.text, "browser": self.article}.get(self.front, "")

    def look(self, picture: bool, whole: bool = False) -> Screen:
        self._check()
        self.looks.append(picture)
        elements = () if self.listless else tuple(self._element(n, c) for n, c in enumerate(self._controls(), 1))
        state = repr((self.stack, self.popup, [c[1:] for c in self._controls()], self.all_of_it))
        width, height = FINGERPRINT_SIZE
        fingerprint = (hashlib.sha256(state.encode()).digest() * (width * height // 32 + 1))[:width * height]
        order = [name for name in ([self.front] if self.popup else []) + self.stack]
        windows = [self._window(name) for name in order]
        return Screen(windows[0] if windows else None, tuple(windows[1:]), elements, self.monitor,
                      fake_jpeg(1280, 720) if picture else None, fingerprint, not self.listless, self.blocked)

    def settle(self, timeout: float = 1.5, least: float = 0.2, beside=None) -> None:
        self._check()
        self.settled.append((round(timeout, 2), least, beside))

    def element_at(self, x: int, y: int) -> Element | None:
        self._check()
        hit = self._hit(x, y)
        return self._element(0, hit) if hit else None

    def _hit(self, x: int, y: int) -> tuple | None:
        return next((c for c in reversed(self._controls()) if c[3].contains(x, y)), None)

    def _check(self) -> None:
        if self.control:
            self.control.check()

    # hands

    def _touch(self, name: str, *what) -> bool:
        """Write the call down. False when the world is frozen."""
        self._check()
        if self.before_touch:
            self.before_touch(name)
            self._check()
        self.calls.append((name, *what))
        problem = self.errors.pop(0) if self.errors else None
        if problem:
            raise DesktopError(problem)
        return not self.frozen

    def click(self, x: int, y: int, button: str = "left", count: int = 1, window: int = 0) -> None:
        self._wanted(window)
        if not self._touch("click", x, y, button, count) or button != "left":
            return
        hit = self._hit(x, y)
        key, role = (hit[0], hit[1]) if hit else ("", "")
        self.all_of_it = False
        if role in ("edit", "document"):
            self.focus[self.front] = key
        self.menu = self.front == "notepad" and key == "file" and not self.menu
        if self.front == "popup" and key == "ok":
            self.popup = ""
        elif self.front == "notepad" and key in ("save", "save_as"):
            self._save(ask=key == "save_as")
        elif self.front == "notepad" and key in ("exit", "close"):
            self.stack.pop(0)
        elif self.front == "save_as" and key:
            self._save_as() if key == "save" else self.stack.pop(0) if key == "cancel" else None
        elif self.front == "replace" and key:
            self.stack.pop(0)
            if key == "yes":
                self._write()
        elif self.front == "discord" and key == "send":
            self._send()

    def drag(self, x1: int, y1: int, x2: int, y2: int, window: int = 0) -> None:
        self._wanted(window)
        self._touch("drag", x1, y1, x2, y2)

    def scroll(self, x: int, y: int, direction: str, notches: int) -> None:
        self._touch("scroll", x, y, direction, notches)

    def reveal(self, text: str, spot: tuple[int, int], down: bool) -> bool:
        self._check()
        return False

    def front_handle(self) -> int:
        return self._window(self.front).handle if self.front else 0

    def _wanted(self, window: int) -> None:
        if window and window != self.front_handle():
            raise DesktopError("Another window has come to the front, so nothing was typed.")

    def type_text(self, text: str, window: int = 0, clear: bool = False) -> None:
        self._wanted(window)
        if clear:
            self.press("ctrl+a", window)
            if not text:
                self.press("backspace", window)
                return
        if not self._touch("type", text):
            return
        for part in text.splitlines(keepends=True):
            self._put(part.rstrip("\n") if self.front in ("discord", "save_as") else part)
            if part.endswith("\n") and self.front in ("discord", "save_as"):
                self._enter()

    def _put(self, text: str) -> None:
        field = {"notepad": "text", "save_as": "name_box", "discord": "message"}.get(self.front)
        if field:
            setattr(self, field, text if self.all_of_it else getattr(self, field) + text)
            self.all_of_it = False

    def press(self, keys: str, window: int = 0) -> None:
        self._wanted(window)
        if not self._touch("press", keys):
            return
        if keys == "ctrl+a":
            self.all_of_it = True
        elif keys in ("backspace", "delete") and self.all_of_it:
            self._put("")
        elif keys == "ctrl+s" and self.front == "notepad":
            self._save()
        elif keys == "enter":
            self._put("\n") if self.front == "notepad" else self._enter()
        elif keys == "esc" and self.front in ("save_as", "replace"):
            self.stack.pop(0)

    def _enter(self) -> None:
        if self.front == "save_as":
            self._save_as()
        elif self.front == "discord":
            self._send()

    def _send(self) -> None:
        if self.message:
            self.sent.append(self.message)
            self.message = ""

    def _save(self, ask: bool = False) -> None:
        if self.file and not ask:
            self.files[self.file] = self.text
        else:
            self.name_box, self.all_of_it = "Untitled.txt", True
            self.stack.insert(0, "save_as")

    def _save_as(self) -> None:
        if "." not in self.name_box:
            self.name_box += ".txt"
        if self.name_box in self.files:
            self.stack.insert(0, "replace")
        else:
            self._write()

    def _write(self) -> None:
        self.file = self.name_box
        self.files[self.file] = self.text
        self.stack.remove("save_as")

    # programs

    def open_app(self, name: str) -> str:
        works, known = self._touch("open_app", name), name.lower().removesuffix(".exe")
        if known not in ("notepad", "discord"):
            raise DesktopError(f'There is no program called "{name}" on this PC.')
        if works:
            self._bring(known)
        return known.capitalize()

    def open_url(self, url: str) -> None:
        if self._touch("open_url", url):
            self.urls.append(url)
            self.page = self.page or "Example page"
            self._bring("browser")

    def facts(self, action) -> Facts:
        """The user's folders are /home/ann/Desktop and so on; `disk` holds what is in them."""
        if action.action == "open_url":
            if action.url.startswith("nothing:"):
                raise DesktopError("Nothing on this PC opens nothing: links.")
            return Facts(opens_with="" if action.url.startswith("http") else "Spotify")
        if action.action != "file":
            return Facts()
        own = tuple(f"/home/ann/{name}" for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"))

        def real(path: str) -> str:
            first, _, rest = path.partition("/")
            return f"/home/ann/{first.capitalize()}/{rest}".rstrip("/") if first in ("desktop", "documents", "downloads", "pictures") else path
        return Facts((real(action.path),), real(action.to) if action.how in ("copy", "move") else "", real(action.path) in self.disk, False, own)

    def direct(self, action) -> tuple[str, str]:
        """Everything that happens without the interface. `direct_answers` says what comes of it, in turn."""
        self._touch("direct", action)
        if action.action == "file" and action.how == "open":
            self._bring("notepad")
        return self.direct_answers.pop(0) if self.direct_answers else ("done", "")

    def switch_to(self, title: str) -> str:
        works = self._touch("switch_to", title)
        for name in self.stack:
            if title.lower() in self._window(name).title.lower():
                if works:
                    self._bring(name)
                return self._window(name).title
        raise DesktopError(f'There is no window called "{title}".')

    def _bring(self, name: str) -> None:
        self.stack = [name, *(other for other in self.stack if other != name)]


# --- people and brains ---

class FakeListener:
    """The user. yes is True, False, a list of answers in turn, or a function that gets the Approval.
    replies are what they answer to questions. Everything the agent showed is kept."""

    def __init__(self, yes=True, replies=()):
        self.yes, self.replies = yes, list(replies)
        self.moods, self.targets, self.approvals, self.questions, self.dances = [], [], [], [], []

    def on_mood(self, mood, text):
        self.moods.append((mood, text))

    def on_dance(self, on):
        self.dances.append(on)

    def on_target(self, rect, label):
        self.targets.append((rect, label))

    def approve(self, approval):
        self.approvals.append(approval)
        return self.yes(approval) if callable(self.yes) else self.yes.pop(0) if isinstance(self.yes, list) else self.yes

    def ask(self, question):
        self.questions.append(question)
        return self.replies.pop(0) if self.replies else ""


class FakeBrain:
    """Gives the answers it was told to, in order; the last one repeats. An answer is a dict, an exception to
    raise, or a function that gets the messages. claude=True gives it the shape of the Claude brain. thinking is
    how long every answer takes. asked holds all messages it got."""

    label = "Fake"

    def __init__(self, *answers, claude=False, can_see=True, thinking=0.0):
        self.answers, self.can_see, self.thinking = list(answers), can_see, thinking
        self.remembers = self.pixels = self.batches = claude
        self.asked, self.schemas = [], []
        self.fresh, self.size, self.spent = True, 0, 0

    def answer(self, messages, schema, interrupted, max_tokens=500):
        if self.remembers and self.fresh and messages[0]["role"] != "recap":
            raise Forgotten("gone")
        self.fresh, self.spent = False, self.spent + 100
        self.asked.append(messages)
        self.schemas.append(schema)
        if interrupted.wait(self.thinking) if self.thinking else interrupted.is_set():
            raise Interrupted
        answer = self.answers[min(len(self.asked), len(self.answers)) - 1]
        answer = answer(messages) if callable(answer) and not isinstance(answer, type) else answer
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def text(self, n=-1):
        """All text of question n in one string."""
        content = self.asked[n][-1]["content"]
        return content if isinstance(content, str) else "\n".join(p.get("text", "(picture)") for p in content)

    def warm_up(self, interrupted): ...
    def close(self): ...

    def forget(self):
        self.fresh = True


class TalkingBrain(FakeBrain):
    """Like Claude: answers in lines of the short language, and hands them over while it is still writing. An answer is
    a text; each line takes `pace` seconds. heard holds what was handed over, cut how many answers were cut short."""
    streams = True

    def __init__(self, *answers, pace=0.0, **more):
        super().__init__(*answers, claude=True, **more)
        self.pace, self.heard, self.cut = pace, [], 0

    def stream(self, messages, interrupted):
        text = self.answer(messages, None, interrupted)
        self.heard.append("")
        for line in text.splitlines(keepends=True):
            if interrupted.wait(self.pace) if self.pace else interrupted.is_set():
                raise Interrupted
            for piece in (line[:4], line[4:]):
                self.heard[-1] += piece
                try:
                    yield piece
                except GeneratorExit:
                    self.cut += len(self.heard[-1]) < len(text)
                    raise
        yield ""


def do(action, thought="ok", **fields):
    """Short for an answer with one action: do("click", id=3, kind="left")."""
    return {"thought": thought, "do": {"action": action, **fields}}


def batch(*actions, thought="ok"):
    """Short for an answer with several: batch({"action": ...}, {"action": ...})."""
    return {"thought": thought, "do": list(actions)}
