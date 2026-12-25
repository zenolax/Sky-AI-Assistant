"""Is everything working on this PC? One check after the other, each on a thread of its own, so that something broken or stuck
only costs that one check. The settings window shows the results; `Sky.exe --check` writes them to data/check.txt."""
from __future__ import annotations

import base64
import io
import json
import logging
import random
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import __version__
from .config import HOME, Settings
from .contracts import BrainError, DesktopError, Interrupted
from .control import Control

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool | None     # None: nothing wrong, but nothing to be proud of either
    detail: str
    hint: str = ""      # what to do about it


class _Problem(Exception):
    """What's wrong and what to do about it."""


def run_checks(settings: Settings, on_result: Callable[[Check], None], cancel: threading.Event,
               hotkey_works: bool | None = None) -> list[Check]:
    """Check everything and report each result as it comes, on the caller's thread. Takes up to a few minutes when a model still
    has to load. Inside the running app, `hotkey_works` saves trying to take the hotkey from ourselves."""
    room = _Room(settings, hotkey_works)
    results = []
    for name, seconds, work in (
            ("Windows", 10, _windows), ("Brain", 45, _brain), ("Answers", 240, _answers), ("Speed", 180, _speed), ("Eyes", 180, _eyes),
            ("Screen", 30, _screen), ("Buttons", 45, _buttons), ("Hotkey", 10, _hotkey), ("Microphone", 20, _microphone),
            ("Speech model", 10, _speech_model), ("Voice", 20, _voice)):
        if cancel.is_set():
            break
        result = _try(name, seconds, work, room, cancel)
        if result is not None:
            log.info("check %s: %s", name, result.ok)
            results.append(result)
            on_result(result)
    room.leave()
    return results


def check_to_file(settings: Settings) -> int:
    """For --check: write every result to data/check.txt as it comes. 0 when nothing is wrong, else 1."""
    HOME.mkdir(parents=True, exist_ok=True)
    with (HOME / "check.txt").open("w", encoding="utf-8") as file:
        def write(line: str) -> None:
            file.write(line + "\n")
            file.flush()

        write(f"Sky {__version__}, {datetime.now():%Y-%m-%d %H:%M}")
        results = run_checks(settings, lambda check: write(as_text(check)), threading.Event())
        wrong = sum(check.ok is False for check in results)
        write(f"{wrong} of {len(results)} need a look" if wrong else "Everything works")
    return 1 if wrong else 0


def as_text(check: Check) -> str:
    """One result, for a file or a bug report."""
    return (f"{ {True: 'ok   ', False: 'WRONG', None: '-    '}[check.ok]} {check.name}: {check.detail}" + (f"\n      {check.hint}" if check.hint and not check.ok else ""))


class _Room:
    """What the checks share."""

    def __init__(self, settings: Settings, hotkey_works: bool | None) -> None:
        self.settings, self.hotkey_works = settings, hotkey_works
        self.brain: Any = None
        self.stop = threading.Event()       # the running check should give up

    def ask(self, question: str, like: dict, schema: dict, picture: bytes | None = None, max_tokens: int = 300) -> dict:
        """One question, with an example of the answer. All of it in one message, since Claude has its system prompt already."""
        if self.brain is None:
            raise _Problem("Skipped, because there's no brain to ask", "")
        question += f"\n\nThis is a test. Answer with one JSON object and nothing else, like this: {json.dumps(like)}"
        content: Any = question
        if picture is not None:
            content = [{"type": "text", "text": question},
                       {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(picture).decode()}}]
        return self.brain.answer([*self._first(), {"role": "user", "content": content}], schema, self.stop, max_tokens)

    @property
    def commands(self) -> bool:
        """Whether this brain answers in the short language of lines.py."""
        return bool(getattr(self.brain, "streams", False))

    def order(self, question: str, picture: bytes | None = None) -> dict:
        """The same for a brain that answers with commands: the first one, as a dict. {} when there is none."""
        from .brain import lines
        from .brain.actions import Invalid
        content: Any = f"This is a test, and nothing will really happen. Do not look or ask. {question}"
        if picture is not None:
            content = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(picture).decode()}}, {"type": "text", "text": content}]
        said = lines.Lines()
        for piece in self.brain.stream([*self._first(), {"role": "user", "content": content}], self.stop):
            said.feed(piece)
        said.ended = True
        try:
            command = said.next()
            return lines.item(command) if command else {}
        except Invalid:
            return {}

    def _first(self) -> list[dict]:
        return [{"role": "recap", "content": ""}] if getattr(self.brain, "fresh", False) else []

    def leave(self) -> None:
        brain, self.brain = self.brain, None
        if brain is not None:
            threading.Thread(target=brain.close, name="check brain close", daemon=True).start()


def _try(name: str, seconds: float, work: Callable[[_Room], Check | tuple], room: _Room, cancel: threading.Event) -> Check | None:
    """Do one check. None when it was cancelled."""
    found: list[Check] = []
    room.stop = stop = threading.Event()

    def run() -> None:
        try:
            ok, detail, hint = (*work(room), "")[:3]
            found.append(Check(name, ok, detail, hint))
        except _Problem as problem:
            found.append(Check(name, False if problem.args[1] else None, *problem.args))
        except (BrainError, DesktopError) as problem:
            found.append(Check(name, False, str(problem), ""))
        except Interrupted:
            pass
        except BaseException as problem:
            log.exception("check %s", name)
            found.append(Check(name, False, f"This check broke down ({type(problem).__name__}: {str(problem)[:150]})",
                               "Unzip a fresh copy of Sky. If that doesn't help, tell us what it says here."))
    thread = threading.Thread(target=run, name=f"check {name}", daemon=True)
    thread.start()
    until = time.monotonic() + seconds
    while thread.is_alive() and time.monotonic() < until:
        if cancel.wait(0.03):
            stop.set()
            return None
    stop.set()
    if thread.is_alive():
        thread.join(1)
    return found[0] if found else Check(name, False, f"No answer after {seconds:.0f} seconds", "Restart Sky and try again.")


# --- the checks ---

def _windows(room: _Room) -> tuple:
    if sys.platform != "win32":
        return None, "This isn't Windows, so there isn't much for Sky to do here"
    import winreg
    build = sys.getwindowsversion().platform_version[2]
    release = ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            release = f" {winreg.QueryValueEx(key, 'DisplayVersion')[0]}"
    except OSError:
        pass
    return build >= 17763, f"Windows {11 if build >= 22000 else 10}{release}, build {build}", \
        "Sky needs Windows 10 from late 2018 or newer. Run Windows Update."


def _brain(room: _Room) -> tuple:
    from .brain import brain_status, open_brain
    status = brain_status(room.settings)
    if not status.ok:
        hint = {"install": "Open Settings and choose Install.", "sign_in": "Open Settings and choose Open Claude Code."}.get(status.fix) or {
            "claude": "Open Claude Code once and see what it says.",
            "key": "Open Settings, pick the service, and paste the key that you got there."}.get(
            room.settings.brain, "Start Open WebUI Desktop, LM Studio or Ollama, load a model that can see, such as Qwen3.5 9B, and try again.")
        raise _Problem(status.detail or status.label, hint)
    room.brain = open_brain(room.settings)
    return True, ". ".join(part.strip().rstrip(".") for part in (status.label, status.detail) if part.strip())


STEP = {"type": "object", "additionalProperties": False, "required": ["thought", "do"], "properties": {
    "thought": {"type": "string"},
    "do": {"type": "object", "additionalProperties": False, "required": ["action", "id"], "properties": {
        "action": {"type": "string", "enum": ["click"]}, "id": {"type": "integer"}}}}}


def _press(room: _Room, count: int) -> tuple[bool, str]:
    """Ask for a click among `count` buttons, like a real step does. (whether it chose right, what it said)"""
    words = ["Apply", "Archive", "Back", "Browse", "Clear", "Copy", "Details", "Edit", "Export", "Find", "Help", "Import", "Print", "Reload", "Zoom"]
    names = [f"{word} {n}" if n else word for n in range(5) for word in words][:count - 1]
    place = random.randrange(count)
    names.insert(place, "Save")
    if room.commands:
        listing = "\n".join(f'{i} "{name}"' for i, name in enumerate(names, 1))
        order = room.order(f"The controls of the window in front:\n{listing}\nTASK: click Save. Answer with that one command.")
        if order.get("action") != "click":
            raise _Problem(f"It answered, but not with the command Sky asked for: {json.dumps(order)[:120]}", "Try another model.")
        return order.get("id") == place + 1 or order.get("name") == "Save", json.dumps(order)
    listing = "\n".join(f'[{i}] button "{name}"' for i, name in enumerate(names, 1))
    answer = room.ask(f"Task: save the document.\nControls:\n{listing}\nWhich one do you click? Keep the thought under ten words.",
                      {"thought": "why", "do": {"action": "click", "id": 0}}, STEP)
    try:
        action = answer["do"][0] if isinstance(answer["do"], list) else answer["do"]        # Claude may send a list
        chosen = action["id"]
        assert action["action"] == "click" and isinstance(answer["thought"], str) and type(chosen) is int
    except (KeyError, IndexError, TypeError, AssertionError):
        raise _Problem(f"It answered, but not in the form Sky asked for: {json.dumps(answer)[:120]}",
                       "Try another model, or a newer version of the program that runs it.") from None
    return chosen == place + 1, json.dumps(answer)


def _answers(room: _Room) -> tuple:
    started = time.monotonic()
    right, _ = _press(room, 5)
    took = time.monotonic() - started
    if not right:
        return False, "It answers in the right form, but clicked the wrong button out of five", "This model may be too small. Try a bigger one."
    return True, "In the right form, and it found the right button" + (f". Waking up took {took:.0f} s" if took > 20 else "")


def _speed(room: _Room) -> tuple:
    started = time.monotonic()
    _, short = _press(room, 60)
    step = time.monotonic() - started
    detail = f"{step:.1f} seconds for a normal step"
    if room.settings.brain == "local":
        # No server says how fast it writes in the same way, so compare a long answer with the short one.
        schema = {"type": "object", "additionalProperties": False, "required": ["story"], "properties": {"story": {"type": "string"}}}
        started = time.monotonic()
        long = json.dumps(room.ask("Write a story of about 120 words about a very round ball.", {"story": "..."}, schema, max_tokens=260), ensure_ascii=False)
        extra = time.monotonic() - started
        if len(long) > 200:
            detail += f", about {len(long) / 4.3 / max(extra, 0.1):.0f} tokens a second"
    if step > 30:
        return False, detail, ("That's too slow to be useful. " + ("Close games, pick a smaller model, or check that it runs on the graphics card."
                               if room.settings.brain == "local" else "Try again later, or a quicker model."))
    return True, detail + (". It works, but bring some patience" if step > 12 else "")


def _eyes(room: _Room) -> tuple:
    from PIL import Image, ImageDraw, ImageFont
    size, button = (1280, 720), (200, 64)
    x, y = random.randrange(40, size[0] - button[0] - 40), random.randrange(60, size[1] - button[1] - 40)
    word = random.choice(["Pineapple", "Umbrella", "Cactus", "Trombone"])
    picture = Image.new("RGB", size, (236, 238, 242))
    draw = ImageDraw.Draw(picture)
    draw.rectangle((0, 0, size[0], 36), fill=(52, 58, 72))
    draw.rounded_rectangle((x, y, x + button[0], y + button[1]), 10, fill=(38, 98, 217))
    draw.text((x + button[0] / 2, y + button[1] / 2), word, fill="white", font=ImageFont.load_default(28), anchor="mm")
    file = io.BytesIO()
    picture.save(file, "JPEG", quality=88)
    if room.commands:
        answer = room.order(f'The picture is the screen, {size[0]} by {size[1]} pixels. No controls are listed. TASK: click "{word}". Answer with that one command.',
                            file.getvalue())
        return _hit(answer, (x, y), button, size, True)
    pixels = bool(room.brain is not None and getattr(room.brain, "pixels", False))
    schema = {"type": "object", "additionalProperties": False, "required": ["x", "y"], "properties": {"x": {"type": "number"}, "y": {"type": "number"}}}
    units = f"in pixels; the picture is {size[0]} by {size[1]}" if pixels else "from 0 to 1000 across the picture and from 0 to 1000 down"
    answer = room.ask(f'Where is the middle of the button "{word}"? Give x and y {units}.', {"x": 0, "y": 0}, schema, file.getvalue())
    return _hit(answer, (x, y), button, size, pixels)


def _hit(answer: dict, corner: tuple[int, int], button: tuple[int, int], size: tuple[int, int], pixels: bool) -> tuple:
    """Whether it pointed at the button."""
    x, y = corner
    try:
        at = [float(answer[axis]) * (1 if pixels else side / 1000) for axis, side in zip("xy", size)]
    except (KeyError, TypeError, ValueError):
        raise _Problem("It doesn't say where things are in a picture", "Pick a model that can see, such as Qwen3.5 9B.") from None
    off = max(abs(at[0] - x - button[0] / 2) - button[0] / 2, abs(at[1] - y - button[1] / 2) - button[1] / 2, 0)
    if off > 12:
        return False, f"It sees, but pointed {off:.0f} pixels next to the button", "Pick a model that is better with pictures, such as Qwen3.5 9B."
    return True, "It found a button in a picture"


def _screen(room: _Room) -> tuple:
    from PIL import Image
    from .hands.desktop import WindowsDesktop
    control = Control()
    control.interrupted = room.stop
    started = time.monotonic()
    screen = WindowsDesktop(control, room.settings, None).look(True)
    took = time.monotonic() - started
    if screen.blocked or not screen.jpeg:
        raise _Problem(screen.blocked or "Windows gave no picture of the screen",
                       "Close whatever covers the screen, such as a Windows permission question, and try again.")
    picture = Image.open(io.BytesIO(screen.jpeg))
    if all(low == high for low, high in picture.convert("RGB").getextrema()):
        raise _Problem("The picture of the screen is one flat color", "Close full-screen games and videos and try again.")
    return True, f"{screen.monitor.width} x {screen.monitor.height}, seen in {took:.1f} seconds"


def _buttons(room: _Room) -> tuple:
    from .hands.desktop import WindowsDesktop
    control = Control()
    control.interrupted = room.stop
    started = time.monotonic()
    count, where = _taskbar(control), "the taskbar"
    if not count:
        screen = WindowsDesktop(control, room.settings, None).look(False)
        count, where = len(screen.elements), screen.window.title if screen.window else "the screen"
    if not count:
        raise _Problem("Windows didn't list a single button", "Restart the PC. If it stays like this, Sky has to work from pictures alone.")
    return True, f"Read {count} things from {where} in {time.monotonic() - started:.1f} seconds"


def _taskbar(control: Control) -> int:
    """How many controls the taskbar lists. It's always there, unlike other windows."""
    import ctypes
    from .contracts import Rect
    from .hands import elements, windows
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.restype = ctypes.c_void_p
    handle = user32.FindWindowW("Shell_TrayWnd", None)
    if not handle:
        return 0
    reader = elements.Reader()
    return len(reader.finish(reader.begin([(handle, "Shell_TrayWnd", windows.rect_of(handle) or Rect(0, 0, 0, 0))]), handle, control) or [])


def _hotkey(room: _Room) -> tuple:
    keys = "+".join(part.capitalize() for part in room.settings.hotkey.split("+"))
    works = room.hotkey_works
    if works is None:
        from .hands.watcher import Watcher
        watcher = Watcher(lambda: None, lambda what: None)
        watcher.start()
        try:
            works = watcher.set_hotkey(room.settings.hotkey)
        finally:
            watcher.close()
        if not works and _already_running():
            return True, f"{keys} calls the Sky that's running"
    if not works:
        raise _Problem(f"Another program uses {keys}", "Choose another one in Settings.")
    return True, f"{keys} is ours"


def _already_running() -> bool:
    """Whether the app itself is open and has the hotkey, seen by the event that keeps a second copy from starting."""
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenEventW.restype = ctypes.c_void_p
    handle = kernel32.OpenEventW(0x100000, False, "Local\\SkySummon")
    if handle:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
    return bool(handle)


def _microphone(room: _Room) -> tuple:
    from .voice.ears import NO_MICROPHONE, QUIET, Ears, EarsError
    ears = Ears(room.settings.ears_model, room.settings.microphone, language=room.settings.language)
    try:
        loudest = ears.loudest(room.stop)
    except EarsError as problem:
        if room.settings.ears or str(problem) != NO_MICROPHONE:
            return False if room.settings.ears else None, str(problem)
        return None, "There is none. That's fine, you can type"
    name = room.settings.microphone or next(iter(ears.microphones()), "The microphone")
    if loudest <= QUIET:
        return None, f"{name} is on, but completely silent. Check that it isn't muted"
    return True, f"{name} hears something"


def _speech_model(room: _Room) -> tuple:
    from .voice.ears import Ears
    ears = Ears(room.settings.ears_model, language=room.settings.language)
    if ears.trouble:
        return False, ears.trouble, "Unzip a fresh copy of Sky."
    if ears.installed():
        if room.settings.wake:
            from .voice.wake import _Spotter
            import numpy
            _Spotter().feed(numpy.zeros(16000, "float32"))
        return True, f"{ears.model} is on this PC" + (", and it listens for “Sky”" if room.settings.wake else "")
    return False if room.settings.ears else None, f"Not on this PC ({ears.download_size()})", "Turn voice on in Settings to download it."


def _voice(room: _Room) -> tuple:
    from .voice.mouth import Mouth
    from .voice.natural import SOMEBODY
    mouth = Mouth(room.settings.voice)
    natural = mouth.natural
    try:
        if natural.possible and natural.installed():
            began = time.monotonic()
            natural.load(SOMEBODY)
            return True, f"{SOMEBODY} and the others are here, ready in {time.monotonic() - began:.1f} s"
        voices = mouth.voices()
    finally:
        mouth.close()
    better = "The better ones are one click away in Settings." if natural.possible else "This processor is too old for the better ones."
    if not voices:
        return None, f"Windows has no voices, so Sky can't talk yet. {better}"
    return True, f"{len(voices)} of Windows' voices. {better}"
