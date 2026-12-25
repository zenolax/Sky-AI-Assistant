"""What a model may answer: the shapes, reading them out of a reply, and checking them.

Nothing a model says is used before validate() has turned it into one of the small classes below.
What validate() complains about goes back to the model, so every message says what to do instead.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import MISSING, dataclass, field, fields, replace
from functools import cache
from typing import Any, ClassVar, Literal, get_args, get_origin, get_type_hints
from urllib.parse import urlsplit

from ..contracts import BrainError, Element, Screen, Window
from ..reminders import moment

Kind = Literal["left", "double", "right"]
Direction = Literal["up", "down", "left", "right"]
GRID = (1000, 1000)


class Invalid(ValueError):
    """An answer that can't be carried out. The message is written for the model."""


class BadAnswer(BrainError):
    """The model answered, but there is no usable JSON in it."""

    def __init__(self, text: str = "", cut_off: bool = False) -> None:
        super().__init__("My brain keeps answering with something I can't read.")
        self.text, self.cut_off = text, cut_off


class Hiccup(BrainError):
    """The brain dropped out in the middle of an answer. Worth one more try."""


class Forgotten(BrainError):
    """The conversation is gone, so the brain has to be told everything again."""


class TooMuch(BrainError):
    """The question doesn't fit in the model's memory. Worth another try with a shorter one."""


@dataclass(frozen=True)
class Action:
    """One thing to do. The thought is only along for the judge, two actions are equal without it."""
    action: ClassVar[str] = ""
    alone: ClassVar[bool] = False       # nothing can follow it in the same answer
    direct = False                      # done without touching the mouse, the keyboard or a window
    tells = False                       # what it finds out has to be read before anything can be called done
    thought: str = field(default="", kw_only=True, compare=False, repr=False)


# Only for a brain that plans ahead: the name on a control instead of its number, and the window it will be in.
def _ahead() -> Any:
    return field(default="", kw_only=True, metadata={"ahead": True})


@dataclass(frozen=True)
class Click(Action):
    action = "click"
    id: int
    kind: Kind = "left"
    name: str = _ahead()
    window: str = _ahead()


@dataclass(frozen=True)
class ClickAt(Action):
    """x and y are on the 0-1000 grid here, whatever the model speaks."""
    action = "click_at"
    x: float
    y: float
    label: str
    kind: Kind = "left"


@dataclass(frozen=True)
class Type(Action):
    action = "type"
    id: int
    text: str
    clear: bool = False
    enter: bool = False
    name: str = _ahead()
    window: str = _ahead()


@dataclass(frozen=True)
class Key(Action):
    action = "key"
    keys: str
    window: str = _ahead()


@dataclass(frozen=True)
class Scroll(Action):
    action = "scroll"
    direction: Direction
    amount: int = 3
    id: int = 0
    until: str = ""


@dataclass(frozen=True)
class Drag(Action):
    action = "drag"
    x1: float
    y1: float
    x2: float
    y2: float
    label: str


@dataclass(frozen=True)
class OpenApp(Action):
    action = "open_app"
    name: str


@dataclass(frozen=True)
class OpenUrl(Action):
    action = "open_url"
    url: str


@dataclass(frozen=True)
class SwitchWindow(Action):
    action = "switch_window"
    title: str


@dataclass(frozen=True)
class Set(Action):
    """Something Windows does without any window: the volume, the brightness, dark mode."""
    action = "set"
    direct = True
    what: str
    to: str = ""
    which: str = ""             # for the volume: only this program


@dataclass(frozen=True)
class Arrange(Action):
    action = "window"
    direct = True
    how: str
    title: str = ""             # "" = the one in front


@dataclass(frozen=True)
class File(Action):
    """Something with a file or a folder, without opening the File Explorer."""
    action = "file"
    how: str
    path: str
    to: str = ""                # where it goes, or the text that goes into it

    @property
    def direct(self) -> bool:
        return self.how != "open"       # that brings up a window, just like starting a program

    @property
    def tells(self) -> bool:
        return self.how in ("read", "list", "find")


@dataclass(frozen=True)
class Run(Action):
    action = "run"
    direct = True
    command: str


@dataclass(frozen=True)
class Wait(Action):
    action = "wait"
    seconds: int = 2


@dataclass(frozen=True)
class Look(Action):
    action = "look"
    alone = tells = True


@dataclass(frozen=True)
class Read(Action):
    action = "read"
    alone = tells = True
    part: int = 1


@dataclass(frozen=True)
class Note(Action):
    action = "note"
    text: str


@dataclass(frozen=True)
class Remember(Action):
    """Something about the user to keep for good, see memory.py."""
    action = "remember"
    thing: str


@dataclass(frozen=True)
class Forget(Action):
    action = "forget"
    words: str


@dataclass(frozen=True)
class Remind(Action):
    """A timer, an alarm or a reminder, or a look at those that are set, see reminders.py."""
    action = "remind"
    how: str                    # "timer", "alarm", "reminder", "list" or "cancel"
    when: str = ""              # "in 20 minutes", "tomorrow 9:00", "every monday 9:00"
    what: str = ""


@dataclass(frozen=True)
class Ask(Action):
    action = "ask"
    alone = True
    question: str


@dataclass(frozen=True)
class Done(Action):
    action = "done"
    alone = True
    summary: str = "Done."


@dataclass(frozen=True)
class GiveUp(Action):
    action = "give_up"
    alone = True
    reason: str = "I couldn't do it."


@dataclass(frozen=True)
class Ignore(Action):
    """It only heard this by chance: somebody was talking to somebody else."""
    action = "ignore"
    alone = True


KINDS: tuple[type[Action], ...] = (Click, ClickAt, Type, Key, Scroll, Drag, OpenApp, OpenUrl, SwitchWindow,
                                   Wait, Look, Read, Note, Ask, Done, GiveUp, Set, Arrange, File, Run, Remember, Forget, Remind, Ignore)
_BY_NAME = {kind.action: kind for kind in KINDS}
_ONLY_AHEAD = (Read, Set, Arrange, File, Run, Remember, Forget, Remind, Ignore)
_NEEDS_EYES = (ClickAt, Drag, Look)


@dataclass(frozen=True)
class Answer:
    actions: tuple[Action, ...]
    thought: str = ""
    plan: tuple[str, ...] = ()
    sure: bool = False          # not from a model: "done" needs no second look
    dropped: int = 0            # actions at the end that were too many


# --- the shape, as a JSON schema for servers that can enforce one ---

@cache
def _fields(kind: type[Action], ahead: bool = True) -> dict[str, Any]:
    hints = get_type_hints(kind)
    return {f.name: hints[f.name] for f in fields(kind) if f.name != "thought" and (ahead or "ahead" not in f.metadata)}


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _shape(kind: type[Action]) -> dict[str, Any]:
    names = {int: "integer", float: "integer", str: "string", bool: "boolean"}
    properties: dict[str, Any] = {"action": {"type": "string", "const": kind.action}}
    for name, hint in _fields(kind, ahead=False).items():
        properties[name] = ({"type": "string", "enum": list(get_args(hint))} if get_origin(hint) is Literal
                            else {"type": names[hint]})
    return _object(properties)


def schema(first: bool = False, can_see: bool = True, has_picture: bool = False, most: int = 1) -> dict[str, Any]:
    """The shape of an answer. Works for llama.cpp's grammar and for OpenAI's strict mode."""
    one = {"anyOf": [_shape(kind) for kind in KINDS
                     if (can_see or kind not in _NEEDS_EYES) and not (kind is Look and has_picture) and kind not in _ONLY_AHEAD]}
    properties: dict[str, Any] = {"thought": {"type": "string"}}
    if first:
        properties["plan"] = {"type": "array", "items": {"type": "string"}}
    properties["do"] = one if most == 1 else {"type": "array", "items": one}
    return _object(properties)


CHECK = _object({"finished": {"type": "boolean"}, "missing": {"type": "string"}})


# --- reading ---

def find_object(text: str) -> dict[str, Any] | None:
    """The JSON object in a reply, without the thinking, code fences and chatter around it."""
    text = re.sub(r"<think(?:ing)?>.*?(?:</think(?:ing)?>|\Z)", "", text, flags=re.S)
    text = re.split(r"</think(?:ing)?>", text)[-1]
    decoder, spare = json.JSONDecoder(strict=False), None
    at = text.find("{")
    while at >= 0:
        try:
            value, end = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            at = text.find("{", at + 1)
            continue
        if any(key in value for key in ("do", "action", "finished")):
            return value
        spare = value if spare is None else spare
        at = text.find("{", end)
    return spare


def clean(text: object, limit: int = 100) -> str:
    """One tidy line: no line breaks, nothing invisible, no broken characters, and never too long."""
    line = str("" if text is None else text)[:limit * 4 + 200]
    line = line.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    line = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c
                   for c in line if unicodedata.category(c) != "Cf")
    line = " ".join(line.split())
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def plainly(text: str) -> str:
    """Words for the user, without what a web page would make of them: no links behind them, no stars, no list of sources."""
    text = re.sub(r"(?:^|(?<=\s))[(*_]*\b(?:sources?|references?)[*_]*:[*_]*\s*(?=[-*\s]*(?:\[|https?:)).*", "", text, flags=re.I | re.S)
    return re.sub(r"\*\*", "", re.sub(r"!?\[([^\]]*)\]\([^)\s]*(?:\s+\"[^\"]*\")?\)", r"\1", text)).strip()


# --- checking ---

def validate(answer: dict[str, Any], screen: Screen, *, can_see: bool = True, has_picture: bool = False,
             frame: tuple[int, int] = GRID, most: int = 1) -> Answer:
    """Turn an answer into actions that can really be carried out on this screen, or raise Invalid.

    frame is the coordinate system the model speaks: the grid, or the size of its picture in pixels.
    """
    if "do" not in answer and "action" in answer:
        answer = {"do": answer, "thought": answer.get("thought")}
    do = answer.get("do")
    do = [do] if isinstance(do, dict) else do
    if not isinstance(do, list) or not do:
        raise Invalid('"do" is missing. Answer like {"thought": "...", "do": '
                      '{"action": "click", "id": 3, "kind": "left"}}.')
    if len(do) > most == 1:
        raise Invalid("Only one action at a time.")
    thought = clean(answer.get("thought"), 400)
    actions: tuple[Action, ...] = ()
    for one in do[:most]:
        actions += (to_action(one, thought, screen, can_see, has_picture, frame, most > 1),)
        if actions[-1].alone:           # what comes after it was planned without knowing what this brings
            break
    dropped = len(do) - len(actions)
    plan = answer.get("plan")
    steps = [clean(step, 120) for step in plan if isinstance(step, str)] if isinstance(plan, list) else []
    return Answer(actions, thought, tuple(step for step in steps if step)[:6], dropped=dropped)


def to_action(item: Any, thought: str, screen: Screen, can_see: bool, has_picture: bool,
              frame: tuple[int, int], ahead: bool) -> Action:
    """One action from a dict, checked against the screen it was chosen for. Raises Invalid."""
    if not isinstance(item, dict):
        raise Invalid('Every action is an object, like {"action": "key", "keys": "ctrl+s"}.')
    name = clean(item.get("action"), 30).lower()
    kind = _BY_NAME.get(name)
    if kind is None or kind in _ONLY_AHEAD and not ahead:
        raise Invalid(f'There is no action "{name}". Choose one of: '
                      f'{", ".join(n for n, k in _BY_NAME.items() if ahead or k not in _ONLY_AHEAD)}.')
    if kind in _NEEDS_EYES and not can_see:
        raise Invalid(f'You get no pictures, so "{name}" is not possible. Use control ids and keys.')
    if kind is Look and has_picture and not screen.view:        # one of a single window leaves something to look at
        raise Invalid("You already have a picture of this screen. Choose another action.")
    given = {}
    for f in fields(kind):
        if f.name == "thought" or "ahead" in f.metadata and not ahead:
            continue
        if item.get(f.name) is not None:
            given[f.name] = _convert(item[f.name], _fields(kind)[f.name], f.name)
        elif f.default is MISSING and f.name == "id" and ahead and (kind is Type or item.get("name")):
            given["id"] = 0         # by name, or where the cursor is
        elif f.default is MISSING:
            raise Invalid(f'"{_SHORT.get(name, name) if ahead else name}" also needs "{f.name}".')
    return _check(kind(**given, thought=thought), screen, frame)


def _convert(value: Any, hint: Any, name: str) -> Any:
    if get_origin(hint) is Literal:
        choice = str(value).strip().lower()
        if choice not in get_args(hint):
            raise Invalid(f'"{name}" must be one of: {", ".join(get_args(hint))}.')
        return choice
    if hint is bool:
        word = str(value).strip().lower()
        if word not in ("true", "yes", "1", "false", "no", "0", ""):
            raise Invalid(f'"{name}" must be true or false.')
        return word in ("true", "yes", "1")
    if hint is str:
        if isinstance(value, (dict, list, bool)):
            raise Invalid(f'"{name}" must be text.')
        return str(value)
    try:
        number = float(value.strip("[]# ") if isinstance(value, str) else value)
    except (TypeError, ValueError, OverflowError):
        number = math.nan
    if isinstance(value, bool) or not math.isfinite(number):
        raise Invalid(f'"{name}" must be a number.')
    return int(number) if hint is int else number


_NOT_FOR_TEXT = {"button", "splitbutton", "link", "checkbox", "radiobutton", "radio", "menuitem", "tab", "tabitem",
                 "image", "slider", "switch", "toggle"}


def role_of(element: Element | None) -> str:
    """The role in one spelling: "Menu item" -> "menuitem"."""
    return re.sub(r"[\s_-]", "", element.role).lower() if element else ""


_SHORT = {"open_app": "open", "open_url": "go", "switch_window": "switch", "click_at": "at", "give_up": "fail"}   # see lines.py
_HOWS = {
    Arrange: {"left": "left", "right": "right", "top": "top", "bottom": "bottom", "max": "max", "maximize": "max", "maximise": "max",
              "full": "max", "min": "min", "minimize": "min", "minimise": "min", "restore": "restore", "close": "close",
              "center": "center", "centre": "center", "middle": "center", "other": "other", "next": "other"},
    File: {"read": "read", "list": "list", "find": "find", "search": "find", "open": "open", "write": "write", "append": "append",
           "folder": "folder", "mkdir": "folder", "copy": "copy", "move": "move", "rename": "move", "trash": "trash",
           "delete": "trash", "remove": "trash", "recycle": "trash"}}
_POWER = {"sleep": "sleep", "lock": "lock", "restart": "restart", "reboot": "restart", "off": "off", "shutdown": "off"}


def _setting(action: Set) -> dict[str, Any]:
    """What to set, in one spelling: volume to 30, +10, mute or unmute; dark to on or off."""
    what, to = action.what.strip().lower(), action.to.strip()
    word = to.lower().rstrip("%").strip()
    if what in ("mute", "unmute"):
        what, word = "volume", "unmute" if what == "unmute" or word in ("off", "false", "no") else "mute"
    if what in ("light", "lightmode"):
        what, word = "dark", "on" if word in ("off", "false", "no") else "off"
    if what == "volume" and word in ("mute", "unmute", "max", "min", "0"):
        return {"what": what, "to": {"max": "100", "min": "0"}.get(word, word)}
    if what in ("volume", "brightness"):
        number = re.fullmatch(r"([+-]?)\s*(\d{1,3})(?:\.\d+)?", {"max": "100", "min": "0"}.get(word, word))
        if number is None or int(number[2]) > 100:
            raise Invalid(f"The {what} goes from 0 to 100, like  set {what} 30  or  set {what} +10.")
        return {"what": what, "to": number[1] + number[2]}
    if what in ("dark", "darkmode"):
        return {"what": "dark", "to": "off" if word in ("off", "false", "no", "0") else "on"}
    if what == "clipboard":
        if not to or len(to) > 100_000:
            raise Invalid('Say what goes on the clipboard: set clipboard "some text".')
        return {"what": what, "to": plain_text(action.to)}
    if what == "power" and word in _POWER:
        return {"what": what, "to": _POWER[word]}
    if what in ("wallpaper", "background") and to:
        return {"what": "wallpaper", "to": clean(to, 400)}
    if what in ("music", "media") and word in ("pause", "stop", "off"):
        return {"what": "music", "to": "pause"}
    if what in ("dance", "dancing"):
        return {"what": "dance", "to": "off" if word in ("off", "false", "no", "0", "stop") else "on"}
    raise Invalid("set only knows volume, brightness, dark (on or off), clipboard, wallpaper, dance (on or off) and power (sleep, lock, restart or off). "
                  "For anything else open the right page, like  go ms-settings:display.")


def _filing(action: File) -> dict[str, Any]:
    path, to = action.path.strip(), action.to
    if not path:
        raise Invalid('Say which one: file read "documents/notes.txt".')
    if action.how in ("copy", "move") and not to.strip():
        raise Invalid(f'Say where it goes: file {action.how} "downloads/a.txt" "documents".')
    if action.how in ("write", "append"):
        to, name = plain_text(to), re.split(r"[/\\]", path)[-1]
        if re.search(r"\.(?:docx?|xlsx?|pptx?|pdf|rtf|odt|ods|odp|png|jpe?g|gif|bmp|webp|mp[34]|wav|zip|exe|dll)$", name, re.I):
            raise Invalid(f"file {action.how} only makes plain text files, like .txt, .md, .csv or .html. For {name} use the program that makes them.")
        path += "" if "." in name.strip(".") or not name else ".txt"
    elif len(to) > 400:
        raise Invalid("That path is too long.")
    if len(path) > 400 or any(unicodedata.category(c) == "Cc" for c in path + (to if action.how not in ("write", "append") else "")):
        raise Invalid("That is not a path.")
    return {"path": path, "to": to}


def _check(action: Action, screen: Screen, frame: tuple[int, int]) -> Action:
    changes: dict[str, Any] = {}
    match action:
        case Click(id=number) | Type(id=number) | Scroll(id=number):
            if number or isinstance(action, Click) and not action.name:
                element = _element(screen, number)
                if isinstance(action, Type) and role_of(element) in _NOT_FOR_TEXT:
                    raise Invalid(f'Control {number} is a {element.role}, not a text box. '
                                  "Click it, or type into a text box.")
    match action:
        case Type(text=text, clear=clear, enter=enter):
            changes["text"] = plain_text(text)
            if not changes["text"] and not clear and not enter:
                raise Invalid('"text" is empty, so there is nothing to type.')
        case Key(keys=keys):
            changes["keys"] = chord(keys)
        case Scroll(amount=amount):
            changes["amount"] = min(max(amount, 1), 10)
            changes["until"] = clean(action.until, 100)
        case Read(part=part):
            changes["part"] = min(max(part, 1), 99)
        case Wait(seconds=seconds):
            changes["seconds"] = min(max(seconds, 1), 10)
        case OpenUrl(url=url):
            changes["url"] = _web_address(url)
        case ClickAt() | Drag():
            for f in ("x", "y") if isinstance(action, ClickAt) else ("x1", "y1", "x2", "y2"):
                size, value = frame["y" in f], getattr(action, f)
                if not 0 <= value <= size:
                    raise Invalid(f"x goes from 0 to {frame[0]} and y from 0 to {frame[1]}.")
                changes[f] = value / size * 1000
            changes["label"] = clean(action.label, 100)
            if not changes["label"]:
                raise Invalid('"label" must say what is there, for example "the play button".')
        case OpenApp(name=text) | SwitchWindow(title=text) | Note(text=text) | Ask(question=text) | Remember(thing=text) | Forget(words=text):
            wanted = next(iter(_fields(type(action))))
            changes[wanted] = clean(text, 600)
            if not changes[wanted]:
                raise Invalid(f'"{wanted}" is empty.')
            if isinstance(action, OpenApp) and len(text) > 200:
                raise Invalid("That is too long for the name of a program.")
            if isinstance(action, Remember) and len(changes[wanted]) > 240:
                raise Invalid("Keep it to one sentence of at most 240 characters, or make several of it.")
        case Remind(how=how, when=when):
            changes = {"how": how.strip().lower(), "when": clean(when, 100), "what": clean(action.what, 200)}
            if changes["how"] not in ("timer", "alarm", "reminder", "list", "cancel"):
                raise Invalid('Say what: timer 10m "pizza", alarm "7:00", remind "tomorrow 9:00" "call the dentist", remind list, or remind cancel "dentist".')
            if changes["how"] in ("timer", "alarm", "reminder") and moment(changes["when"]) is None:
                raise Invalid(f'I can\'t make out the time "{changes["when"][:40]}", or it is over. Write it like "in 20 minutes", "18:30", "tomorrow 9:00", '
                              '"friday 12:00", "every monday 9:00" or "2027-01-31 15:00".')
        case Set():
            changes |= _setting(action) | {"which": clean(action.which, 100)}
        case Arrange(how=how) | File(how=how):
            changes["how"] = _HOWS[type(action)].get(how.strip().lower(), "")
            if not changes["how"]:
                verb, knows = type(action).action, ", ".join(dict.fromkeys(_HOWS[type(action)].values()))
                raise Invalid(f'{verb} doesn\'t know "{clean(how, 30)}". It knows: {knows}.')
            changes |= {"title": clean(action.title, 100)} if isinstance(action, Arrange) else _filing(replace(action, how=changes["how"]))
        case Run(command=text):
            changes["command"] = plain_text(text).strip()
            if not changes["command"] or len(text) > 4000:
                raise Invalid("The command is empty." if not text.strip() else "That command is too long to be checked. Split it up.")
        case Done(summary=text):
            changes["summary"] = clean(text, 1500) or Done.summary
        case GiveUp(reason=text):
            changes["reason"] = clean(text, 600) or GiveUp.reason
    for f in ("name", "window"):
        if isinstance(action, (Click, Type, Key)) and getattr(action, f, ""):
            changes[f] = clean(getattr(action, f), 100)
    values = {f.name: getattr(action, f.name) for f in fields(action)}
    return type(action)(**(values | changes))


def _element(screen: Screen, number: int) -> Element:
    element = screen.element(number)
    if element is None:
        last = max((e.id for e in screen.elements), default=0)
        raise Invalid(f"There is no control {number}. " + (f"The list goes up to {last}." if last else
                      "No controls are listed right now, so use keys, or click_at if you have a picture."))
    return element


def plain_text(text: str) -> str:
    """Text that can be typed: line breaks and tabs stay, broken and control characters go."""
    text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    text = re.sub("\r\n|[\r\v\f\x85\u2028\u2029]", "\n", text)     # every line break there is, because each one presses Enter
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")


def _web_address(url: str) -> str:
    """The address as it will be opened. Which addresses are fine is the judge's business."""
    url = url.strip().strip("<>\"'").replace(" ", "%20")
    if url and not re.match(r"[a-z][a-z0-9+.\-]*:(?!\d+(?:[/?#]|$))", url, re.I):
        here = re.match(r"/*(?:localhost|127\.|\[::1\])", url, re.I)
        url = ("http://" if here else "https://") + url.lstrip("/")
    try:
        parts = urlsplit(url)
        fine = bool(parts.hostname or parts.scheme not in ("", "http", "https")) and (parts.port or True)
    except ValueError:
        fine = False
    if not fine or "\\" in url or any(c.isspace() or unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in url):
        raise Invalid("That is not a web address. Give one like https://example.com.")
    return url


MODIFIERS = ("ctrl", "alt", "shift", "win")
_NAMED = {"enter", "tab", "esc", "space", "backspace", "delete", "insert", "home", "end", "pageup", "pagedown", "up",
          "down", "left", "right", "printscreen", "capslock", "numlock", "scrolllock", "pause", "menu", "volumeup",
          "volumedown", "volumemute", "playpause", "nexttrack", "previoustrack", *(f"f{n}" for n in range(1, 25))}
_ALSO = {"control": "ctrl", "ctl": "ctrl", "cmd": "ctrl", "command": "ctrl", "option": "alt", "windows": "win",
         "super": "win", "meta": "win", "winkey": "win", "windowskey": "win", "return": "enter", "escape": "esc",
         "del": "delete", "ins": "insert", "pgup": "pageup", "pgdn": "pagedown", "pgdown": "pagedown",
         "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right", "uparrow": "up",
         "downarrow": "down", "leftarrow": "left", "rightarrow": "right", "spacebar": "space", "bksp": "backspace",
         "prtsc": "printscreen", "prtscn": "printscreen", "apps": "menu", "contextmenu": "menu", "mute": "volumemute",
         "prevtrack": "previoustrack",
         "plus": "+", "minus": "-", "comma": ",", "period": ".", "dot": ".", "slash": "/"}


def chord(keys: str) -> str:
    """One key or combination in its standard spelling, e.g. "Control + S" -> "ctrl+s"."""
    text = keys.strip().lower()
    if len(text) > 1 and "+" not in text and "-" in text:
        text = text.replace("-", "+")
    parts = [re.sub(r"[\s_]", "", part) for part in re.split(r"\+(?!$)", text)] if len(text) > 1 else [text]
    parts = [_ALSO.get(part, part) for part in parts]
    held, key = parts[:-1], parts[-1]
    if (any(part not in MODIFIERS for part in held) or len(set(parts)) != len(parts)
            or not (key in _NAMED or key in MODIFIERS or (len(key) == 1 and key.isprintable()))):
        raise Invalid(f'I can\'t press "{clean(keys, 40)}". Give one key or one combination, '
                      "like enter, esc, f5, ctrl+s or win+d.")
    return "+".join([m for m in MODIFIERS if m in held] + [key])


# --- in words ---

_KEY_LABELS = {"esc": "Esc", "pageup": "Page Up", "pagedown": "Page Down", "printscreen": "Print Screen",
               "volumeup": "Volume Up", "volumedown": "Volume Down", "volumemute": "Mute", "playpause": "Play/Pause",
               "nexttrack": "Next Track", "previoustrack": "Previous Track", "capslock": "Caps Lock"}


def key_label(keys: str) -> str:
    """ "ctrl+s" -> "Ctrl+S" """
    parts = [p for p in keys.split("+") if p] + (["+"] if keys.endswith("+") else [])
    return "+".join(_KEY_LABELS.get(p, p.upper() if len(p) < 2 or p[0] == "f" and p[1:].isdigit() else p.capitalize())
                    for p in parts)


def describe(action: Action, element: Element | None = None, room: int = 48) -> str:
    """What the user reads while it happens. Never longer than room."""
    def quote(start: str, text: str) -> str:
        return f'{start} "{clean(text, max(room - len(start) - 3, 8))}"'

    match action:
        case Click(kind=kind) | ClickAt(kind=kind):
            start = {"left": "Clicking", "double": "Double-clicking", "right": "Right-clicking"}[kind]
            label = (element.name if element else "") or getattr(action, "label", "") or getattr(action, "name", "")
            return quote(start, label) if label.strip() else f"{start} a {element.role if element else 'spot'}"[:room]
        case Type(text=text, enter=enter) if text.strip() or not enter:
            if text.strip():
                return quote("Typing", text)
            return "Clearing the text" if action.clear else "Typing a space"
        case Type():
            return "Pressing Enter"
        case Key(keys=keys):
            return f"Pressing {key_label(keys)}"
        case Scroll(direction=direction, until=until):
            return quote("Looking for", until) if until else f"Scrolling {direction}"
        case Drag(label=label):
            return quote("Dragging", label)
        case OpenApp(name=name):
            return f"Opening {clean(name[:1].upper() + name[1:], room - 8)}"
        case OpenUrl(url=url):
            return f"Opening {clean(_place(url), room - 8)}"
        case SwitchWindow(title=title):
            return quote("Switching to", title)
        case Set(what=what, to=to, which=which):
            whose = f"{which[:1].upper()}{which[1:]}" if which else "the volume" if what == "volume" else "the brightness"
            return clean({"volume": f"Muting {which or 'the sound'}" if to == "mute" else f"Unmuting {which or 'the sound'}" if to == "unmute"
                          else f"Turning {whose} {'up' if to[0] == '+' else 'down' if to[0] == '-' else 'to'} {to.lstrip('+-')}%",
                          "brightness": f"Turning {whose} {'up' if to[0] == '+' else 'down' if to[0] == '-' else 'to'} {to.lstrip('+-')}%",
                          "dark": f"Switching to {'dark' if to == 'on' else 'light'} mode", "clipboard": "Copying that for you",
                          "wallpaper": "Changing the wallpaper", "music": "Pausing it", "dance": "Dancing" if to == "on" else "Taking a bow",
                          "power": {"sleep": "Going to sleep", "lock": "Locking the PC", "restart": "Restarting", "off": "Shutting down"}
                          .get(to, "")}[what], room)
        case Arrange(how=how, title=title):
            does = {"max": "Maximizing", "min": "Minimizing", "restore": "Restoring", "close": "Closing"}.get(how, "Moving")
            return quote(does, title) if title else f"{does} the window"
        case File(how=how, path=path):
            does = {"read": "Reading", "list": "Looking in", "find": "Looking for", "open": "Opening", "write": "Writing", "append": "Adding to",
                    "folder": "Making the folder", "copy": "Copying", "move": "Moving", "trash": "Throwing away"}[how]
            return quote(does, path if how == "find" else re.split(r"[/\\]", path.rstrip("/\\"))[-1] or path)
        case Run():
            return "Running a command"
        case Wait(seconds=seconds):
            return "Waiting a second" if seconds == 1 else f"Waiting {seconds} seconds"
        case Look():
            return "Taking a closer look"
        case Read():
            return "Reading the page"
        case Note():
            return "Making a note"
        case Remember(thing=text):
            return quote("Remembering", text)
        case Remind(how=how):
            return {"timer": "Starting a timer", "alarm": "Setting an alarm", "reminder": "Making a note of it", "list": "Looking at your reminders"}.get(how, "Taking that back")
        case Forget(words=text):
            return quote("Forgetting", text)
        case Ask():
            return "Asking you something"
        case GiveUp():
            return "Giving up"
    return "Finishing up"


def record(action: Action, element: Element | None = None) -> str:
    """The same for the model: one short line for the list of steps so far."""
    there = f'{element.role} "{clean(element.name, 60)}"' if element else f'"{name}"' if (name := getattr(action, "name", "")) else ""
    match action:
        case Click(kind=kind):
            return f"{'' if kind == 'left' else kind + ' '}click {there}"
        case ClickAt(kind=kind, label=label):
            return f'{"" if kind == "left" else kind + " "}click at "{clean(label, 60)}"'
        case Type(text=text, clear=clear, enter=enter):
            what = [f'type "{clean(text, 80)}"' if text else ""]
            what = ["clear the box" if clear else "", *what, "press Enter" if enter else ""]
            return f"{', '.join(w for w in what if w)} in {there or 'the focused box'}"
        case Key(keys=keys):
            return f"key {keys}"
        case Scroll(direction=direction, amount=amount, until=until):
            return (f'scroll {direction} until "{clean(until, 60)}"' if until else f"scroll {direction} {amount}") + (
                f" in {there}" if there else "")
        case Drag(label=label):
            return f'drag "{clean(label, 60)}"'
        case OpenApp(name=text) | OpenUrl(url=text) | SwitchWindow(title=text):
            return f'{action.action} "{clean(text, 100)}"'
        case Wait(seconds=seconds):
            return f"wait {seconds} s"
        case Set(what=what, to=to, which=which):
            return f"set {what} {clean(to, 40)}" + (f' "{which}"' if which else "")
        case Arrange(how=how, title=title):
            return f"window {how}" + (f' "{clean(title, 60)}"' if title else "")
        case File(how=how, path=path, to=to):
            return f'file {how} "{clean(path, 120)}"' + (f' "{clean(to, 80)}"' if to else "")
        case Run(command=text):
            return f'run "{clean(text, 160)}"'
        case Remember(thing=text) | Forget(words=text):
            return f'{action.action} "{text}"'
        case Remind(how=how, when=when, what=text):
            return " ".join([how if how in ("timer", "alarm") else "remind" if how == "reminder" else f"remind {how}", *(f'"{part}"' for part in (when, text) if part)])
    return action.action


def _place(url: str) -> str:
    """Where an address leads, the way people would say it."""
    try:
        parts = urlsplit(url)
        return _LEADS_TO.get(parts.scheme) or (parts.hostname or "").removeprefix("www.") or url
    except ValueError:
        return url


_LEADS_TO = {"spotify": "Spotify", "steam": "Steam", "ms-settings": "Settings", "discord": "Discord", "mailto": "a new mail",
             "com.epicgames.launcher": "Epic Games", "ms-windows-store": "the Microsoft Store", "obsidian": "Obsidian", "slack": "Slack",
             "vscode": "VS Code", "whatsapp": "WhatsApp", "tg": "Telegram"}


_APPS = {"msedge": "Edge", "explorer": "File Explorer", "winword": "Word", "powerpnt": "PowerPoint", "olk": "Outlook",
         "ms-teams": "Teams", "code": "VS Code", "windowsterminal": "Terminal", "wt": "Terminal",
         "cmd": "Command Prompt", "powershell": "PowerShell", "pwsh": "PowerShell", "conhost": "the console",
         "systemsettings": "Settings", "mspaint": "Paint", "calculatorapp": "Calculator", "steamwebhelper": "Steam",
         "taskmgr": "Task Manager", "regedit": "Registry Editor", "searchhost": "Windows Search", "vlc": "VLC",
         "startmenuexperiencehost": "the Start menu", "obs64": "OBS", "whatsapp.root": "WhatsApp"}


def app_name(window: Window | None) -> str:
    """What people call the program a window belongs to."""
    if window is None or window.kind in ("Progman", "WorkerW"):
        return "the desktop"
    stem = window.app.lower().removesuffix(".exe")
    if stem in ("", "applicationframehost"):        # a Store app: only its title says what it is
        return clean(re.split(r" [-–—] ", window.title)[-1], 40) or "this window"
    return _APPS.get(stem) or clean(stem[:1].upper() + stem[1:], 40)
