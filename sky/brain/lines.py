"""The short language Claude answers in: one command per line, like  click 12  or  type 3 "hello" enter.

A command that is short to write is quick to come, and each one can be carried out while the next is still being
written. What comes out of here is the same kind of dict as in a JSON answer, so it goes through the same checks.
"""
from __future__ import annotations

import re
from typing import Any, NamedTuple

from .actions import Invalid, plainly

_NUMBER = re.compile(r"[\[(#]?(-?\d+(?:\.\d+)?)[\]),.]?")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/"}


class Word(NamedTuple):
    text: str
    quoted: bool = False
    raw: str = ""           # what stood between the quotes, for paths and commands: "C:\new" has no line break in it

    @property
    def number(self) -> float | None:
        found = None if self.quoted else _NUMBER.fullmatch(self.text)
        return float(found[1]) if found else None


class Command(NamedTuple):
    verb: str
    words: tuple[Word, ...]
    line: str
    thought: str = ""


class Lines:
    """Takes an answer apart while it is still coming in."""

    def __init__(self) -> None:
        self.text = ""              # everything so far
        self.ended = False
        self.thought = ""           # the last line that started with #
        self._at = 0

    def feed(self, piece: str) -> None:
        self.text += piece

    def next(self) -> Command | None:
        """The next command, or None when there is none, or not all of it yet."""
        while True:
            start = self._at
            while start < len(self.text) and self.text[start].isspace():
                start += 1
            if start >= len(self.text):
                return None
            if self.text[start] == "#" or self.text.startswith("```", start) or "```".startswith(self.text[start:start + 3]):
                end = self.text.find("\n", start)
                if end < 0 and not self.ended:
                    return None
                line = self.text[start:end if end >= 0 else len(self.text)]
                self._at = start + len(line)
                if line.startswith("#"):
                    self.thought = " ".join(line.strip("# \t\r").split())[:400]
                continue
            words, end = _split(self.text, start, self.ended)
            if words is None:
                return None
            self._at = end
            if len(words) > 1 and re.fullmatch(r"[-*•]|\d+[.)]", words[0].text):
                words.pop(0)            # it made a list of it
            first = words[0]
            return Command("" if first.quoted else first.text, tuple(words[1:]), self.text[start:end].strip(), self.thought)


def _split(text: str, at: int, ended: bool) -> tuple[list[Word] | None, int]:
    """The words of the line that starts here, and where it ends. None when the end isn't there yet."""
    words: list[Word] = []
    while True:
        while at < len(text) and text[at] in " \t\r":
            at += 1
        if at >= len(text):
            return (words, at) if ended else (None, at)
        if text[at] == "\n":
            return words, at
        if text[at] == '"':
            end = _closing(text, at + 1)
            if end < 0:
                if not ended:
                    return None, at
                raise Invalid('The last line has no closing ". Keep it shorter, or split it up.')
            raw = text[at + 1:end]
            words.append(Word(_plain(raw), True, raw.replace('\\"', '"')))
            at = end + 1
        else:
            end = at
            while end < len(text) and not text[end].isspace() and text[end] != '"':
                end += 1
            if end >= len(text) and not ended:
                return None, at
            if text[at:end] == "#" and words:           # a remark behind the command
                end = text.find("\n", at)
                return (words, end if end >= 0 else len(text)) if end >= 0 or ended else (None, at)
            words.append(Word(text[at:end]))
            at = end


def _closing(text: str, at: int) -> int:
    """Where a quoted text ends: at the first " without a \\ in front of it."""
    while at < len(text):
        if text[at] == "\\":
            at += 2
        elif text[at] == '"':
            return at
        else:
            at += 1
    return -1


def _plain(raw: str) -> str:
    def one(found: re.Match[str]) -> str:
        what = found[1]
        if len(what) == 5:
            return chr(int(what[1:], 16))
        return _ESCAPES.get(what, found[0])
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", one, raw, flags=re.S)


# --- what the commands mean ---

VERBS = ("open", "go", "set", "window", "file", "run", "click", "type", "key", "scroll", "switch", "wait", "read", "look", "at",
         "drag", "note", "remember", "forget", "timer", "alarm", "remind", "ask", "done", "fail", "ignore")
_KINDS = ("left", "double", "right")


def item(command: Command) -> dict[str, Any]:
    """The command as a dict, the way it would stand in a JSON answer. Raises Invalid when it makes no sense."""
    verb, words = command.verb, list(command.words)
    if verb not in VERBS:
        raise Invalid(f'There is no command "{verb[:30] or command.line[:30]}". Every line starts with one of: {", ".join(VERBS)}.')
    if verb == "run" and not (len(words) == 1 and words[0].quoted):
        return {"action": "run", "command": command.line[command.line.index("run") + 3:].strip()}       # with all its quotes
    found = _MEANING[verb](words)
    if words:
        raise Invalid(f'In  {command.line[:80]}  the part from "{words[0].text[:40]}" on makes no sense. '
                      'Texts and names go in "double quotes", with \\" for a quote inside.')
    return found


def _take(words: list[Word], *wanted: str) -> str:
    """The first of these words, taken out of the list, or ""."""
    for n, word in enumerate(words):
        if not word.quoted and word.text.lower() in wanted:
            return words.pop(n).text.lower()
    return ""


def _after(words: list[Word], *names: str) -> Word | None:
    """What follows one of these words, like the title after  in. Both are taken out of the list."""
    for n, word in enumerate(words[:-1]):
        if not word.quoted and word.text.lower() in names:
            words.pop(n)
            return words.pop(n)
    return None


def _number(words: list[Word]) -> float | None:
    if words and words[0].number is not None:
        return words.pop(0).number
    return None


def _quoted(words: list[Word]) -> str | None:
    if words and words[0].quoted:
        return words.pop(0).text
    return None


def _rest(words: list[Word]) -> str:
    """All that is left on the line, for what may stand there without quotes."""
    text = " ".join(word.text for word in words)
    words.clear()
    return text


def _numbers(words: list[Word], count: int, what: str) -> list[float]:
    found = [_number(words) for _ in range(count)]
    if None in found:
        raise Invalid(f"This needs {count} numbers: {what}.")
    return [n for n in found if n is not None]


def _some(**fields: Any) -> dict[str, Any]:
    return {name: value for name, value in fields.items() if value not in (None, "")}


def _click(words: list[Word]) -> dict[str, Any]:
    window, kind = _after(words, "in"), _take(words, *_KINDS)
    number = _number(words)
    name = _quoted(words) if number is None else None
    if number is None and not name:
        raise Invalid('Say what to click: click 12, or by name: click "Save" in "Save as".')
    return _some(action="click", id=number, name=name, kind=kind, window=window and window.text)


def _type(words: list[Word]) -> dict[str, Any]:
    window, box = _after(words, "in"), _after(words, "into")
    clear, enter = bool(_take(words, "clear")), bool(_take(words, "enter"))
    number = _number(words)
    text = _quoted(words) or ""
    if box is not None:
        number = box.number if box.number is not None else number
    return _some(action="type", id=number, name=box.text if box and box.number is None else "", window=window and window.text) | {
        "text": text, "clear": clear, "enter": enter}


def _key(words: list[Word]) -> dict[str, Any]:
    window = _after(words, "in")
    return _some(action="key", window=window and window.text, keys=_rest(words).replace(" ", ""))


def _scroll(words: list[Word]) -> dict[str, Any]:
    until, inside = _after(words, "until"), _after(words, "at", "in")
    direction = _take(words, "up", "down", "left", "right") or "down"
    return _some(action="scroll", direction=direction, amount=_number(words), id=inside.number if inside else None,
                 until=until.text if until else None)


def _at(words: list[Word]) -> dict[str, Any]:
    kind = _take(words, *_KINDS)
    x, y = _numbers(words, 2, 'at 500 300 "the play button"')
    return _some(action="click_at", kind=kind, label=_quoted(words)) | {"x": x, "y": y}


def _drag(words: list[Word]) -> dict[str, Any]:
    x1, y1, x2, y2 = _numbers(words, 4, 'drag 100 200 400 200 "the slider"')
    return _some(action="drag", label=_quoted(words)) | {"x1": x1, "y1": y1, "x2": x2, "y2": y2}


def _set(words: list[Word]) -> dict[str, Any]:
    what = _rest([words.pop(0)]).lower() if words else ""
    which = words.pop(1).text if len(words) == 2 and words[1].quoted else ""
    return _some(action="set", what=what, which=which) | {"to": _rest(words)}


def _window(words: list[Word]) -> dict[str, Any]:
    how = words.pop(0).text.lower() if words and not words[0].quoted else ""
    return _some(action="window", how=how, title=_rest(words))


def _file(words: list[Word]) -> dict[str, Any]:
    how = words.pop(0).text.lower() if words and not words[0].quoted else ""
    path = (words.pop(0).raw or "") if words and words[0].quoted else words.pop(0).text if words else ""
    second = words.pop(0) if words else Word("")
    to = second.text if how in ("write", "append") else second.raw or second.text
    return _some(action="file", how=how, path=path) | {"to": to}


def _remind(words: list[Word]) -> dict[str, Any]:
    how = _take(words, "list", "cancel")
    if how:
        return _some(action="remind", how=how, what=_rest(words))
    when = words.pop(0).text if words else ""
    return _some(action="remind", how="reminder", when=when, what=_rest(words))


def _ringing(kind: str, words: list[Word]) -> dict[str, Any]:
    """timer 1h 30m "pizza"  or  alarm "7:00" "gym": the time may stand in quotes or not."""
    when = ""
    if words and words[0].quoted:
        when = words.pop(0).text
    while words and not words[0].quoted:
        when = f"{when} {words.pop(0).text}".strip()
    return _some(action="remind", how=kind, when=f"in {when}" if kind == "timer" and not when.startswith("in ") else when, what=_rest(words))


_MEANING = {
    "click": _click, "type": _type, "key": _key, "scroll": _scroll, "at": _at, "drag": _drag, "set": _set, "window": _window,
    "file": _file, "run": lambda words: _some(action="run", command=words.pop(0).raw),
    "open": lambda words: _some(action="open_app", name=_rest(words)),
    "go": lambda words: _some(action="open_url", url=_rest(words)),
    "switch": lambda words: _some(action="switch_window", title=_rest(words)),
    "wait": lambda words: _some(action="wait", seconds=_number([Word(words.pop(0).text.rstrip("s"))] if words else [])),
    "read": lambda words: _some(action="read", part=_number(words)),
    "look": lambda words: {"action": "look"},
    "note": lambda words: _some(action="note", text=_rest(words)),
    "remember": lambda words: _some(action="remember", thing=_rest(words)),
    "forget": lambda words: _some(action="forget", words=_rest(words)),
    "timer": lambda words: _ringing("timer", words), "alarm": lambda words: _ringing("alarm", words), "remind": _remind,
    "ask": lambda words: _some(action="ask", question=_rest(words)),
    "done": lambda words: _some(action="done", summary=plainly(_rest(words))),
    "fail": lambda words: _some(action="give_up", reason=_rest(words)),
    "ignore": lambda words: (words.clear(), {"action": "ignore"})[1],
}
