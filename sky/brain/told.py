"""What Claude has already been told about the screen, so that it only hears what is new.

It remembers the conversation, so saying everything again at every step would only cost the user more of their
plan. For that, a control keeps its number for as long as it is there, and after the first list of a window
only the changes follow.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace

from ..contracts import Element, Screen
from .actions import GRID, app_name, clean, role_of

MOST = 150              # things in one list
OLD = 8                 # a list this many messages ago is given in full again
_ROLES = {"button": "", "link": "", "splitbutton": "", "menuitem": "menu ", "listitem": "item ", "treeitem": "item ",
          "combobox": "combo ", "columnheader": "column ", "checkbox": "", "radiobutton": "", "switch": "switch "}
_USUAL = {"checked", "unchecked", "collapsed", ""}      # said by a mark, or not worth a word


class Told:
    """The numbers and the lists of one conversation."""

    def __init__(self) -> None:
        self.forget(numbers=True)

    def forget(self, numbers: bool = False) -> None:
        """A new conversation knows nothing. The numbers may stay, as nobody minds where they start."""
        if numbers:
            self._numbers: dict[tuple, int] = {}
            self._next = 1
        self._lists: dict[int, tuple[int, dict[int, str], Counter[str]]] = {}   # window -> when, numbered lines, texts
        self._others: list[str] = []
        self._messages = 0

    def number(self, screen: Screen) -> Screen:
        """The same screen, with every control under the number it already had."""
        handle = screen.window.handle if screen.window else 0
        names = Counter((e.role, e.name) for e in screen.elements)
        numbered = []
        for e in screen.elements:
            # A name that is there twice doesn't say which one it is, and after scrolling it may be another one.
            single = e.name.strip() and names[e.role, e.name] == 1
            key = (handle, e.role, e.name) if single else (handle, e.role, e.name, e.rect)
            if key not in self._numbers:
                self._numbers[key], self._next = self._next, self._next + 1
            numbered.append(replace(e, id=self._numbers[key]))
        return replace(screen, elements=tuple(numbered))

    def scene(self, screen: Screen, frame: tuple[int, int], picture: bool, limit: int = MOST) -> str:
        """The screen in as few words as possible. Only call it for what really gets sent."""
        self._messages += 1
        window = screen.window
        if window is None:
            lines = ["SCREEN: only the desktop, no window in front."]
        else:
            lines = [f'SCREEN: {app_name(window)}, window "{clean(window.title, 100)}"']
            if window.elevated:
                lines.append("It runs as administrator, so Windows does not let you touch it.")
        if picture:
            lines.append(f"The picture shows {'this window' if screen.view else 'the whole screen'}" + (". x and y go from 0 to 1000 across it." if frame == GRID else f", {frame[0]}x{frame[1]} pixels."))
        others = [clean(w.title, 50) for w in screen.windows if w.title.strip()][:8]
        if others != self._others:
            lines.append("Behind it: " + (", ".join(f'"{title}"' for title in others) or "nothing"))
            self._others = others
        lines += self._list(screen, frame, limit)
        if not screen.elements_ok or not screen.elements:
            lines.append(("Windows can't list what is in this window. " if not screen.elements_ok else "No controls are listed. ")
                         + ("Go by the picture and use click_at, or keys." if picture else "Use look for a picture, or use keys."))
        return "\n".join(lines)

    def _list(self, screen: Screen, frame: tuple[int, int], limit: int) -> list[str]:
        chosen = _choose(screen.elements, limit)
        if not chosen:
            return []
        twins = Counter((e.role, e.name) for e in chosen)
        said = {e.id: _describe(e, screen, frame, twins[e.role, e.name] > 1 or not e.name.strip()) for e in chosen}
        numbered = {e.id: said[e.id] for e in chosen if e.clickable}
        texts = Counter(said[e.id] for e in chosen if not e.clickable)
        handle = screen.window.handle if screen.window else 0
        when, known, known_texts = self._lists.get(handle, (-OLD, {}, Counter()))
        self._lists[handle] = self._messages, numbered, texts
        new = [e for e in chosen if (known.get(e.id) != said[e.id] if e.clickable else said[e.id] not in known_texts)]
        gone = sorted(known.keys() - numbered.keys())
        left_out = [f"({len(screen.elements) - len(chosen)} more left out)"] if len(chosen) < len(screen.elements) else []
        if self._messages - when >= OLD or len(new) + len(gone) > 0.6 * len(chosen):
            return ["CONTROLS", *_rows(chosen, said), *left_out]
        lines = ["CONTROLS: the ones you know" + (", and new or different:" if new else ", nothing new.")]
        return lines + _rows(new, said) + ([f"Gone: {_ranges(gone)}"] if gone else [])


def _choose(elements: tuple[Element, ...], limit: int) -> list[Element]:
    """What fits: boxes first, then things to click, but always some of the text."""
    if len(elements) <= limit:
        return list(elements)
    boxes = [e for e in elements if e.focused or role_of(e) in ("edit", "combobox")][:limit // 4]
    links = [e for e in elements if e.clickable and e not in boxes]
    texts = [e for e in elements if not e.clickable and e not in boxes]
    room = limit - len(boxes)
    words = min(len(texts), max(room - len(links), room // 4))
    chosen = {id(e) for e in (*boxes, *links[:room - words], *texts[:words])}
    return [e for e in elements if id(e) in chosen]


def _describe(e: Element, screen: Screen, frame: tuple[int, int], where: bool) -> str:
    """One control: 12 "Save". Its place only when the name alone doesn't tell which one it is."""
    role, state = role_of(e), {part.strip() for part in e.state.split(",")}
    name = '"{}"'.format(clean(e.name, 90).replace('"', "'"))
    if not e.clickable and role != "document":
        return name if role == "text" else f"{clean(e.role, 20)} {name}"
    mark = ""
    if "checked" in state or "unchecked" in state:
        mark = "[x] " if "checked" in state else "[ ] "
        if role == "radiobutton":
            mark = mark.replace("[", "(").replace("]", ")")
    line = f"{e.id} {_ROLES.get(role, clean(e.role, 20) + ' ')}{mark}{name}"
    if e.password:
        line += " password, only the user can fill this in"
    elif "unreadable" in state:
        line += " = (can't be read)"
    elif e.value.strip():
        line += ' = "{}"'.format(clean(e.value, 160).replace('"', "'"))
    if where:
        area = screen.area
        line += " at {},{}".format(*(min(max(round((at - start) / max(length, 1) * size), 0), size) for at, start, length, size in (
            (e.rect.center[0], area.left, area.width, frame[0]), (e.rect.center[1], area.top, area.height, frame[1]))))
    extra = [word for word in e.state.split(", ") if word not in _USUAL | {"unreadable"} and not (word == "selected" and mark)]
    return " ".join([line, *extra, *(["focused"] if e.focused else [])])


def _rows(chosen: list[Element], said: dict[int, str]) -> list[str]:
    """What stands next to each other on the screen stands on one line, so the layout can be seen without a picture."""
    rows: list[list[str]] = []
    last: Element | None = None
    for e in chosen:
        beside = last is not None and last.rect.top <= e.rect.center[1] < last.rect.bottom and e.rect.left >= last.rect.left
        if beside and len(rows[-1]) < 12:
            rows[-1].append(said[e.id])
        else:
            rows.append([said[e.id]])
        last = e
    return ["  ".join(row) for row in rows]


def _ranges(numbers: list[int]) -> str:
    """3, 7-12, 40"""
    parts, start = [], None
    for n, following in zip(numbers, [*numbers[1:], None]):
        start = n if start is None else start
        if following != n + 1:
            parts.append(str(n) if start == n else f"{start}-{n}")
            start = None
    return ", ".join(parts)
