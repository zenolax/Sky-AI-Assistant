"""The controls in the front window, read through UI Automation and boiled down to what helps a model.

Reading happens on a thread of its own, because a program that hangs would otherwise hang us with it. Everything
is fetched in one call per window; walking the tree piece by piece would take seconds.
"""
from __future__ import annotations

import logging
import os
import queue
import re
import statistics
import threading
import time
import unicodedata
from collections.abc import Callable
from ctypes import wintypes
from typing import Any, NamedTuple

import numpy as np

from ..contracts import Element, Rect, Window, says
from ..control import Control
from .win32 import prepare_com, prepare_thread, user32
from .windows import clean

log = logging.getLogger("sky.eyes")

MOST_CLICKABLE, MOST_TEXT = 110, 50
MOST_READ = 200_000     # characters of a page or document
MOST_MARKED = 50_000    # and of what somebody has marked in it
LIMIT = 2.5             # seconds a window gets to list its controls
POINT_LIMIT = 0.3       # and to say what is under one point

# --- what UI Automation calls things ------------------------------------------------------------------

BUTTON, CALENDAR, CHECKBOX, COMBO, EDIT, LINK, IMAGE, LIST_ITEM = range(50000, 50008)
MENU_ITEM, PROGRESS, RADIO, SCROLLBAR, SLIDER, SPINNER = 50011, 50012, 50013, 50014, 50015, 50016
TAB_ITEM, TEXT, TREE_ITEM, CUSTOM, GROUP, THUMB = 50019, 50020, 50024, 50025, 50026, 50027
DATA_ITEM, DOCUMENT, SPLIT_BUTTON, PANE, HEADER_ITEM, TITLE_BAR = 50029, 50030, 50031, 50033, 50035, 50037

CLICKABLE = {BUTTON: "button", CHECKBOX: "checkbox", COMBO: "combo box", EDIT: "edit", LINK: "link",
             LIST_ITEM: "list item", MENU_ITEM: "menu item", RADIO: "radio button", SLIDER: "slider",
             SPINNER: "spinner", TAB_ITEM: "tab", TREE_ITEM: "tree item", DATA_ITEM: "list item",
             SPLIT_BUTTON: "split button", HEADER_ITEM: "column header"}
READABLE = {TEXT: "text", IMAGE: "image", PROGRESS: "progress bar"}
CONTAINERS = {CALENDAR: "calendar", 50008: "list", 50009: "menu", 50010: "menu bar", SCROLLBAR: "scroll bar",
              50017: "status bar", 50018: "tab bar", 50021: "tool bar", 50022: "tool tip", 50023: "tree",
              CUSTOM: "custom", GROUP: "group", THUMB: "thumb", 50028: "grid", DOCUMENT: "document",
              50032: "window", PANE: "pane", 50034: "header", 50036: "table", TITLE_BAR: "title bar",
              50038: "separator", 50039: "semantic zoom", 50040: "app bar"}
WEB = ("Chrome", "Gecko", "InternetExplorer", "MicrosoftEdge")
SCROLLS, ROWS = (50008, 50023, 50028, 50036), (LIST_ITEM, TREE_ITEM, DATA_ITEM)     # what scrolls, and what's in it

# When two of these are the same thing twice, the higher one is the one to keep.
RANK = {"edit": 9, "link": 8, "button": 8, "checkbox": 8, "radio button": 8, "switch": 8, "combo box": 7,
        "menu item": 7, "tab": 7, "split button": 7, "slider": 6, "spinner": 6, "list item": 5, "tree item": 5,
        "column header": 4}
FORM = {"edit", "combo box", "checkbox", "radio button", "switch", "slider", "spinner"}     # useful even without a name

_ASKS = (r"(enter|type|your|the|a|an|my|current|old|new|choose|create|set|confirm|repeat|re-?enter|verify|account|"
         r"login|sign-?in|network|wi-?fi|user|master)")
_SECRET = re.compile(rf"^({_ASKS}\W+)*(password|passcode|passphrase|pass phrase|kennwort|passwort|mot de passe|"
                     r"contraseña|senha|wachtwoord|пароль|密码|密碼|パスワード|비밀번호|hasło|lösenord)"
                     r"(\W+(again|confirmation|required|optional))*\W*$", re.IGNORECASE)


class Raw(NamedTuple):
    """One control as UI Automation reports it. None means the control has no such thing."""
    type: int
    rect: Rect
    name: str = ""
    local: str = ""             # what the program itself calls this kind of control
    enabled: bool = True
    password: bool = False
    focused: bool = False
    focusable: bool = False
    invokable: bool = False     # does something when pressed
    value: str = ""
    read_only: bool | None = None
    toggle: int | None = None   # 0 off, 1 on, 2 in between
    selected: bool | None = None
    expanded: int | None = None  # 0 collapsed, 1 expanded
    help: str = ""
    id: str = ""
    cls: str = ""
    framework: str = ""
    layer: int = 0              # which window it is in, topmost first
    mute: bool = False          # a box that won't say what it holds


def is_secret(raw: Raw) -> bool:
    """A password box, also while "show password" makes it look like an ordinary one."""
    return raw.password or (raw.type == EDIT and bool(_SECRET.match(clean(raw.name or raw.help))))


# Letters typed on one of these do something else, if anything: in a list of mails, "e" may archive one.
_NO_BOX = {BUTTON, CHECKBOX, LINK, IMAGE, LIST_ITEM, MENU_ITEM, RADIO, SCROLLBAR, SLIDER, TAB_ITEM, TREE_ITEM, SPLIT_BUTTON, HEADER_ITEM, 50008, 50009, 50010, 50018, 50021, 50023}


def takes_text(raw: Raw) -> bool:
    """False when it is certain that somebody who has this in front of them can't write in it. A web page as a whole may only be what a
    browser tells before it has a list of what is on it."""
    return raw.type not in _NO_BOX and not (raw.read_only is True and (raw.type == EDIT or raw.type == DOCUMENT and raw.framework not in WEB))


def readable_id(text: str) -> str:
    """'Form.btnSaveFile' -> 'btn Save File'. Empty for ids no person chose: numbers, hashes, class names."""
    text = text.rsplit(".", 1)[-1]                      # Qt gives the whole path of the thing
    if not 2 < len(text) <= 40 or not re.fullmatch(r"[A-Za-z][A-Za-z _-]*\d?", text) or re.match(r"Q[A-Z]", text):
        return ""
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"[_-]+", " ", text))
    return clean(words)


def role_of(raw: Raw) -> tuple[str, bool] | None:
    """(role, clickable), or None for frames and decoration."""
    if raw.type == BUTTON and raw.cls == "ToggleSwitch":
        return "switch", True
    acts = raw.invokable or raw.toggle is not None or raw.selected is not None or raw.expanded in (0, 1)
    if raw.framework in WEB and raw.type in (LIST_ITEM, DATA_ITEM, HEADER_ITEM) and not acts and not raw.focusable:
        return "text", False                            # a bullet point or a table cell, nothing to press
    if raw.type in CLICKABLE:
        return CLICKABLE[raw.type], True
    if raw.type == DOCUMENT:
        if raw.framework in WEB:                        # a web page: its title and address are worth reading
            return "document", False
        return ("document" if raw.read_only else "edit"), True
    if raw.type in READABLE:
        return READABLE[raw.type], raw.invokable
    if raw.type in (CUSTOM, GROUP, PANE) and (acts or (raw.type == CUSTOM and raw.focusable)):
        local = clean(raw.local, 30).lower()
        return local if raw.type == CUSTOM and local else CONTAINERS[raw.type], True
    return None


def to_element(raw: Raw, id: int = 0, role: str = "", clickable: bool | None = None) -> Element:
    known = role_of(raw)
    role = role or (known[0] if known else CONTAINERS.get(raw.type, "custom"))
    clickable = clickable if clickable is not None else bool(known and known[1])
    secret = is_secret(raw)
    state = []
    if raw.toggle in (0, 1) and role not in ("edit", "text", "image"):
        state.append("checked" if raw.toggle else "unchecked")
    if raw.selected and role not in ("edit", "text"):
        state.append("selected")
    if raw.expanded in (0, 1) and role != "edit":
        state.append("expanded" if raw.expanded else "collapsed")
    if not raw.enabled:
        state.append("disabled")
    if role == "document" and raw.framework in WEB and raw.read_only is False:
        state.append("editable")
    if raw.mute and role == "edit" and not secret:
        state.append("unreadable")
    name = clean(raw.name) or (clean(raw.help) or readable_id(raw.id) if clickable else "")
    return Element(id, role, name, raw.rect, "" if secret else clean(raw.value, 200), ", ".join(state), raw.focused,
                   secret, clickable)


# --- boiling it down ----------------------------------------------------------------------------------

def _inside(inner: Rect, outer: Rect, slack: int = 3) -> bool:
    return (inner.left >= outer.left - slack and inner.top >= outer.top - slack
            and inner.right <= outer.right + slack and inner.bottom <= outer.bottom + slack)


def _area(r: Rect) -> int:
    return r.width * r.height


class _Item:
    """A control on its way to becoming an Element."""
    __slots__ = ("raw", "role", "clickable", "name")

    def __init__(self, raw: Raw, role: str, clickable: bool) -> None:
        self.raw, self.role, self.clickable, self.name = raw, role, clickable, clean(raw.name)


class _Map:
    """Finds what surrounds a control. With arrays, because spreadsheets have a thousand of them."""

    def __init__(self, items: list[_Item]) -> None:
        self.items = items
        self._edges = np.array([(*i.raw.rect, i.raw.layer) for i in items], np.int64).reshape(-1, 5).T

    def around(self, item: _Item, slack: int = 3) -> list[_Item]:
        """Everything that contains this item, smallest first."""
        left, top, right, bottom, layer = self._edges
        r = item.raw.rect
        hits = np.flatnonzero((left <= r.left + slack) & (top <= r.top + slack) & (right >= r.right - slack)
                              & (bottom >= r.bottom - slack) & (layer == item.raw.layer))
        return sorted((self.items[n] for n in hits if self.items[n] is not item), key=lambda i: _area(i.raw.rect))


def _fold_text(items: list[_Item]) -> list[_Item]:
    """Drop text that only repeats the control it is in. A control without a name takes the text as its name."""
    controls = _Map([i for i in items if i.clickable])
    texts = _Map([i for i in items if not i.clickable and i.role != "document"])
    gone: set[int] = set()
    inside: dict[int, list[_Item]] = {}
    for text in texts.items:
        if any(id(t) not in gone and text.name.casefold() in t.name.casefold() for t in texts.around(text)):
            gone.add(id(text))
            continue
        home = next(iter(controls.around(text)), None)
        if home is None:
            continue
        said = f"{home.name} {clean(home.raw.value, 200)}".casefold()
        if text.name.casefold() in said or (
                home.role in ("edit", "combo box") and home.raw.rect.height < 3 * text.raw.rect.height):
            gone.add(id(text))
        elif not home.name and home.role != "edit":
            inside.setdefault(id(home), []).append(text)
    for item in controls.items:
        words = inside.get(id(item), [])
        if 0 < len(words) <= 6:                             # more than that is a whole section, not a label
            item.name = clean(" ".join(text.name for text in words))
            gone |= {id(text) for text in words}
    return [i for i in items if id(i) not in gone]


def _fold_twins(items: list[_Item]) -> list[_Item]:
    """The same thing listed twice, one inside the other, such as a list entry and the link in it, becomes one."""
    controls = _Map([i for i in items if i.clickable])
    gone: set[int] = set()
    for inner in sorted(controls.items, key=lambda i: _area(i.raw.rect)):
        for outer in controls.around(inner):
            if id(inner) in gone:
                break
            if id(outer) in gone:
                continue
            if inner.name and outer.name:
                if inner.name.casefold() != outer.name.casefold():
                    continue
            elif _area(inner.raw.rect) * 2 < _area(outer.raw.rect):
                continue                                    # one of them has no name, and they are different things
            keep, drop = (inner, outer) if RANK.get(inner.role, 3) > RANK.get(outer.role, 3) else (outer, inner)
            gone.add(id(drop))
            keep.name = keep.name or drop.name
            a, b = keep.raw, drop.raw
            keep.raw = a._replace(focused=a.focused or b.focused, password=a.password or b.password,
                                  value=a.value or b.value, enabled=a.enabled and b.enabled,
                                  toggle=b.toggle if a.toggle is None else a.toggle,
                                  selected=b.selected if a.selected is None else a.selected,
                                  expanded=b.expanded if a.expanded not in (0, 1) else a.expanded)
    return [i for i in items if id(i) not in gone]


def reading_order(items: list, rect_of: Callable[[Any], Rect]) -> list:
    """Top to bottom in rows, left to right within a row. Something tall counts where it starts."""
    if not items:
        return []
    tall = 1.6 * statistics.median(rect_of(i).height for i in items)

    def line(item) -> float:
        r = rect_of(item)
        return r.top + min(r.height, tall) / 2

    rows: list[tuple[float, float, list]] = []
    for item in sorted(items, key=lambda i: (line(i), rect_of(i).left)):
        y = line(item)
        if rows and y - rows[-1][0] <= rows[-1][1]:
            rows[-1][2].append(item)
        else:
            rows.append((y, max(min(rect_of(item).height, tall) * 0.35, 4), [item]))
    return [item for _, _, row in rows for item in sorted(row, key=lambda i: rect_of(i).left)]


def _in_view(row: Raw, rect: Rect, lists: list[Raw]) -> Rect | None:
    """The part of a row that its list shows. None when most of it is scrolled out of sight: a click would miss it."""
    around = next((l.rect for l in reversed(lists) if l.layer == row.layer and l.rect.overlap(rect)), None)
    seen = rect.overlap(around) if around else rect
    return seen if seen and seen.height * 2 >= row.rect.height and seen.width * 4 >= rect.width else None


def gist(text: str, limit: int = 200) -> str:
    """The beginning and the end of a long text: where it is from, and what was just typed."""
    text = " ".join(text[:4000].split()) if len(text) <= 4000 else f"{text[:2000]} {text[-2000:]}"
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[:80].rstrip()} … {text[-(limit - 83):].lstrip()}"


def boil_down(raws: list[Raw], clips: list[Rect], showing: Callable[[Rect, int], Rect | None]) -> tuple[Element, ...]:
    """From everything UI Automation said to the few things worth telling a model.

    `clips` is the visible area of each layer. `showing(rect, layer)` gives the part of rect nothing else covers.
    """
    bars = [(r.layer, r.rect) for r in raws if r.type == SCROLLBAR]
    titles = [(r.layer, r.rect) for r in raws if r.type == TITLE_BAR]
    items: list[_Item] = []
    lists: list[Raw] = []
    for raw in raws:
        if raw.type in SCROLLS:
            lists.append(raw)
            continue
        found = role_of(raw)
        rect = raw.rect.overlap(clips[raw.layer])
        if rect and raw.type in ROWS and raw.framework not in WEB:
            rect = _in_view(raw, rect, lists)
        if not found or not rect or rect.width < 3 or rect.height < 3:
            continue
        role, clickable = found
        if any(layer == raw.layer and _inside(raw.rect, bar, 0) for layer, bar in bars):
            continue                                                    # arrows and grip of a scroll bar
        if raw.type == MENU_ITEM and any(layer == raw.layer and _inside(raw.rect, bar) for layer, bar in titles):
            continue                                                    # the window's own little menu
        if clickable and raw.type in (CUSTOM, GROUP, PANE) and _area(rect) * 2 > _area(clips[raw.layer]):
            continue                                                    # the whole window, not a thing in it
        item = _Item(raw._replace(rect=rect), role, clickable)
        if not clickable and not (any(c.isalnum() for c in item.name) or (role == "progress bar" and raw.value)):
            continue
        items.append(item)
    items = _fold_text(items)
    for item in items:
        if item.clickable and not item.name:
            item.name = clean(item.raw.help) or readable_id(item.raw.id)
    kept = []
    for item in _fold_twins(items):
        if item.clickable and not item.name and item.role not in FORM:
            continue
        rect = showing(item.raw.rect, item.raw.layer)
        if rect:
            item.raw = item.raw._replace(rect=rect, name=item.name)
            kept.append(item)
    ordered = [item for layer in range(len(clips))
               for item in reading_order([i for i in kept if i.raw.layer == layer], lambda i: i.raw.rect)]
    last = len(clips) - 1

    def click_worth(item: _Item) -> tuple:
        rank = RANK.get(item.role, 3)
        return (item.raw.layer == last, not item.raw.focused, not item.raw.enabled,
                0 if item.role in FORM else 1 if rank >= 7 else 2 if rank >= 4 else 3)

    def text_worth(item: _Item) -> tuple:
        return item.raw.layer == last, item.role == "image", len(item.name) > 60

    chosen = {id(i) for i in sorted((i for i in ordered if i.clickable), key=click_worth)[:MOST_CLICKABLE]}
    chosen |= {id(i) for i in sorted((i for i in ordered if not i.clickable), key=text_worth)[:MOST_TEXT]}
    final = [i for i in ordered if id(i) in chosen]
    return tuple(to_element(i.raw, n, i.role, i.clickable) for n, i in enumerate(final, 1))


# --- asking Windows -----------------------------------------------------------------------------------

P_RECT, P_TYPE, P_LOCAL, P_NAME, P_FOCUS, P_FOCUSABLE = 30001, 30003, 30004, 30005, 30008, 30009
P_ENABLED, P_ID, P_CLASS, P_HELP, P_PASSWORD, P_OFFSCREEN = 30010, 30011, 30012, 30013, 30019, 30022
P_FRAMEWORK, P_INVOKE, P_HAS_VALUE, P_VALUE, P_READ_ONLY, P_RANGE = 30024, 30031, 30043, 30045, 30046, 30047
P_EXPANDED, P_SELECTED, P_TOGGLE = 30070, 30079, 30086
PROPERTIES = (P_RECT, P_TYPE, P_LOCAL, P_NAME, P_FOCUS, P_FOCUSABLE, P_ENABLED, P_ID, P_CLASS, P_HELP, P_PASSWORD,
              P_OFFSCREEN, P_FRAMEWORK, P_INVOKE, P_HAS_VALUE, P_VALUE, P_READ_ONLY, P_RANGE, P_EXPANDED, P_SELECTED, P_TOGGLE)
SLEEPY = ("Chrome_WidgetWin", "MozillaWindowClass")         # build their tree only once somebody has asked


class Automation:
    """UI Automation itself. Lives and dies on one worker thread."""

    def __init__(self) -> None:
        prepare_thread()
        prepare_com()
        import comtypes
        import comtypes.client
        self._error = comtypes.COMError
        library = os.environ.get("SKY_UIA_TLB") or os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"), "System32", "UIAutomationCore.dll")
        module = comtypes.client.GetModule(library)         # slow the first time ever: it writes a wrapper to disk
        self._uia = None
        for maker, interface in (("CUIAutomation8", "IUIAutomation2"), ("CUIAutomation", "IUIAutomation")):
            try:
                self._uia = comtypes.CoCreateInstance(getattr(module, maker)._reg_clsid_, getattr(module, interface),
                                                      comtypes.CLSCTX_INPROC_SERVER)
                break
            except (AttributeError, OSError, self._error) as error:
                log.info("no %s: %s", maker, error)
        if self._uia is None:
            raise OSError("UI Automation is not available")
        for name, milliseconds in (("ConnectionTimeout", 1000), ("TransactionTimeout", 2000)):
            self._try(lambda: setattr(self._uia, name, milliseconds))
        self._text = getattr(module, "IUIAutomationTextPattern", None)
        self._scrolls_to = getattr(module, "IUIAutomationScrollItemPattern", None)
        self._listing, self._full = self._request(full=False), self._request(full=True)
        self._on_screen = self._uia.CreatePropertyCondition(P_OFFSCREEN, False)
        self._parents = self._try(lambda: self._uia.ControlViewWalker)
        self._woken: dict[int, float] = {}

    def _try(self, action: Callable[[], Any]) -> Any:
        try:
            return action()
        except (AttributeError, OSError, ValueError, self._error):      # ValueError: comtypes got nothing at all back
            return None

    def _request(self, full: bool):
        request = self._uia.CreateCacheRequest()
        for number in PROPERTIES:
            request.AddProperty(number)
        request.TreeScope = 1                                       # each control itself, not what's below it
        self._try(lambda: setattr(request, "AutomationElementMode", int(full)))
        return request

    def _raw(self, control, layer: int = 0, clip: Rect | None = None) -> Raw | None:
        """Copy one control out of the cache. Never looks at the value of a password box."""
        def get(number: int, kind: type, default=None):
            value = self._try(lambda: control.GetCachedPropertyValueEx(number, True))
            return value if isinstance(value, kind) else default

        r = control.CachedBoundingRectangle
        rect = Rect(r.left, r.top, r.right, r.bottom)
        if clip is not None and (rect.width <= 0 or rect.height <= 0 or rect.overlap(clip) is None):
            return None
        type_ = control.CachedControlType
        if clip is not None and (type_ in CONTAINERS and type_ not in
                                 (CUSTOM, GROUP, PANE, DOCUMENT, SCROLLBAR, TITLE_BAR, *SCROLLS) or get(P_OFFSCREEN, bool)):
            return None
        raw = Raw(type_, rect, control.CachedName or "", get(P_LOCAL, str, "") if type_ == CUSTOM else "",
                  get(P_ENABLED, bool, True), get(P_PASSWORD, bool, False), get(P_FOCUS, bool, False),
                  get(P_FOCUSABLE, bool, False), get(P_INVOKE, bool, False), help=get(P_HELP, str, ""),
                  id=get(P_ID, str, ""), cls=get(P_CLASS, str, ""), framework=get(P_FRAMEWORK, str, ""), layer=layer)
        if type_ not in (TEXT, IMAGE, EDIT, SCROLLBAR, TITLE_BAR):
            raw = raw._replace(toggle=get(P_TOGGLE, int), selected=get(P_SELECTED, bool), expanded=get(P_EXPANDED, int))
        if type_ in (EDIT, COMBO, DOCUMENT, SPINNER, SLIDER, PROGRESS, CUSTOM, DATA_ITEM) and not is_secret(raw):
            value = get(P_VALUE, str, "")
            tells = get(P_HAS_VALUE, bool) or get(P_READ_ONLY, bool) is not None    # else "" may also mean "won't tell"
            raw = raw._replace(mute=type_ in (EDIT, DOCUMENT) and not value and not tells)
            if not value and type_ in (SPINNER, SLIDER, PROGRESS):
                number = get(P_RANGE, (int, float))
                value = f"{number:g}" if number is not None else ""
            raw = raw._replace(value=gist(value), read_only=get(P_READ_ONLY, bool))
        return raw

    def _find(self, handle: int, layer: int, clip: Rect) -> list[Raw]:
        found = self._uia.ElementFromHandle(handle).FindAllBuildCache(4, self._on_screen, self._listing)   # 4 = all below
        raws = []
        for n in range(found.Length if found else 0):
            raw = self._try(lambda: self._raw(found.GetElement(n), layer, clip))
            if raw:
                raws.append(raw)
        if any(raw.mute for raw in raws):
            raws = self._listen(handle, raws)
        return raws

    def _listen(self, handle: int, raws: list[Raw]) -> list[Raw]:
        """Ask boxes that don't simply say what they hold for their text. Notepad and Word are like that."""
        kinds = [self._uia.CreatePropertyCondition(P_TYPE, kind) for kind in (DOCUMENT, EDIT)]
        texts: dict[tuple, str] = {}
        found = self._try(lambda: self._uia.ElementFromHandle(handle).FindAllBuildCache(
            4, self._uia.CreateAndCondition(self._uia.CreateOrCondition(*kinds), self._on_screen), self._full))
        for n in range(min(found.Length if found else 0, 12)):
            control = found.GetElement(n)
            raw = self._try(lambda: self._raw(control))
            if raw is None or not raw.mute or is_secret(raw):
                continue
            words = self._try(lambda: control.GetCurrentPattern(10014).QueryInterface(self._text))      # 10014 = its text
            if words:
                start = self._try(lambda: words.DocumentRange.GetText(4000))
                if start is not None and len(start) >= 4000:        # long: what can be seen matters more than the end
                    seen = self._try(lambda: words.GetVisibleRanges())
                    parts = [self._try(lambda: seen.GetElement(k).GetText(4000)) or "" for k in range(min(seen.Length, 20))] if seen else []
                    start = start[:200] + "\n" + "\n".join(parts)
                if start is not None:
                    texts[raw.type, tuple(raw.rect)] = tidy(start)
        return [raw if (text := texts.get((raw.type, tuple(raw.rect)))) is None else raw._replace(value=gist(text), mute=False)
                for raw in raws]

    def list(self, layers: list[tuple[int, str, Rect]]) -> list[Raw]:
        """Everything in these windows: (handle, class name, visible area), topmost first."""
        raws = []
        for layer, (handle, kind, clip) in enumerate(layers):
            if layer < len(layers) - 1:                             # a menu may be gone again by now; that's fine
                raws += self._try(lambda: self._find(handle, layer, clip)) or []
                continue
            found = self._find(handle, layer, clip)
            if kind.startswith(SLEEPY) and looks_empty(found) and time.monotonic() - self._woken.get(handle, -99) > 30:
                self._woken[handle] = time.monotonic()
                time.sleep(0.4)
                found = self._find(handle, layer, clip)
            raws += found
        return raws

    def at(self, x: int, y: int) -> Raw | None:
        """The control under a point. For a bare word or picture, the button around it."""
        control = self._uia.ElementFromPointBuildCache(wintypes.POINT(x, y), self._full)    # comtypes wants its own kind
        best = None
        for _ in range(5):
            raw = self._raw(control) if control else None
            if raw is None or raw.type in (50032, TITLE_BAR):           # reached the window itself
                break
            found = role_of(raw)
            if found and found[1]:
                inner = best.name if best else ""
                if raw.name or raw.help or inner or readable_id(raw.id) or found[0] in FORM:
                    return raw._replace(name=raw.name or inner)
            if best is None or not best.name:
                best = raw
            control = self._try(lambda: self._parents.GetParentElementBuildCache(control, self._full))
        return best

    def reveal(self, handle: int, text: str, spot: tuple[int, int], down: bool) -> bool:
        """Have a program scroll to the nearest thing with this text, the asked direction first. Only works where it
        lists what is out of sight, as web pages and plain Windows lists do."""
        named = (self._try(lambda: self._uia.CreatePropertyConditionEx(P_NAME, text, 3))        # in any case, or part of it
                 or self._uia.CreatePropertyCondition(P_NAME, text))
        found = self._uia.ElementFromHandle(handle).FindAllBuildCache(4, named, self._full)
        placed, somewhere = [], []
        for n in range(min(found.Length if found else 0, 300)):
            control = found.GetElement(n)
            raw = self._try(lambda: self._raw(control))
            if raw is None or not says(raw.name, text):
                continue
            if raw.rect.width > 0 and raw.rect.height > 0:
                away = raw.rect.top - spot[1] if down else spot[1] - raw.rect.bottom
                placed.append((away < 0, abs(away), n, control))
            else:
                somewhere.append(control)
        near = [control for *_, control in sorted(placed, key=lambda thing: thing[:3])]
        for control in near[:5] or (somewhere if len(somewhere) == 1 else []):      # of several, who knows which is next
            skill = self._try(lambda: control.GetCurrentPattern(10017))             # 10017 = can be scrolled to
            if skill:
                skill.QueryInterface(self._scrolls_to).ScrollIntoView()
                return True
        return False

    def at_cursor(self, back: int = 1) -> "Cursor":
        """What there is to know about the place where somebody types, with so many characters in front of it."""
        control, nowhere = self._try(lambda: self._uia.GetFocusedElementBuildCache(self._full)), False
        for n in range(5):                                          # the text may belong to something around it
            raw = self._try(lambda: self._raw(control)) if control else None
            if raw is None:
                break
            if is_secret(raw):
                return Cursor(True)
            nowhere = nowhere if n else not takes_text(raw)
            pattern = self._try(lambda: control.GetCurrentPattern(10014))
            ranges = self._try(lambda: pattern.QueryInterface(self._text).GetSelection()) if pattern else None
            if ranges:
                parts = [self._try(lambda: ranges.GetElement(n).GetText(MOST_MARKED)) or "" for n in range(min(ranges.Length, 50))]
                if marked := tidy("\n".join(parts)):
                    return Cursor(False, marked, None, nowhere)
                before = self._try(lambda: ranges.GetElement(0).Clone()) if ranges.Length else None
                if before is not None and self._try(lambda: before.MoveEndpointByUnit(0, 0, -back)) is not None:   # its start, so many characters back
                    return Cursor(False, "", self._try(lambda: before.GetText(4 * back)), nowhere)
                return Cursor(False, "", None, nowhere)
            control = self._try(lambda: self._parents.GetParentElementBuildCache(control, self._full))
        return Cursor(False, None, None, nowhere)

    def read(self, handle: int) -> str:
        """All text of the documents and big boxes in a window, also what is scrolled out of sight."""
        window = self._uia.ElementFromHandle(handle)
        kinds = [self._uia.CreatePropertyCondition(P_TYPE, kind) for kind in (DOCUMENT, EDIT)]
        both = self._uia.CreateAndCondition(self._uia.CreateOrCondition(*kinds),
                                            self._uia.CreatePropertyCondition(P_PASSWORD, False))
        found, texts = window.FindAll(4, both), []
        for n in range(min(found.Length if found else 0, 40)):
            control = found.GetElement(n)
            pattern = self._try(lambda: control.GetCurrentPattern(10014))           # 10014 = its text
            if pattern:
                text = self._try(lambda: pattern.QueryInterface(self._text).DocumentRange.GetText(MOST_READ))
                texts.append(text or "")
            else:
                texts.append(self._try(lambda: control.GetCurrentPropertyValue(P_VALUE)) or "")
        return longest([text for text in texts if isinstance(text, str)])


class Cursor(NamedTuple):
    """The place where somebody types."""
    secret: bool = False            # a password box
    marked: str | None = None       # the text that is marked there, "" for none, None when the program doesn't say
    before: str | None = None       # what stands in front of it, "" at the very beginning, None when nobody knows
    nowhere: bool = False           # certainly no place to write


def longest(texts: list[str]) -> str:
    """The text worth reading: a page has a few boxes next to the one that holds everything."""
    return max((tidy(text) for text in texts), key=len, default="")


def tidy(text: str) -> str:
    """Text the way a person would copy it: no invisible characters, no walls of empty lines."""
    text = "".join(c for c in re.sub("\r\n|[\r\v\f\x85\u2028\u2029]", "\n", text)
                   if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs") and c != "\ufffc")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return re.sub("\n{3,}", "\n\n", "\n".join(lines)).strip()


def looks_empty(raws: list[Raw]) -> bool:
    """Whether a browser-like window hasn't got its page ready yet."""
    pages = [r.rect for r in raws if r.type == DOCUMENT]
    if not pages:
        return True
    page = max(pages, key=_area)
    return sum(r.type != DOCUMENT and _inside(r.rect, page) for r in raws if r.name) < 3


# --- the thread it happens on -------------------------------------------------------------------------

class _Job:
    def __init__(self, work: Callable[[Automation], Any]) -> None:
        self.work, self.result, self.failed = work, None, True
        self.started, self.done = threading.Event(), threading.Event()
        self.pointless = False                              # nobody is waiting for it any more


class _Worker(threading.Thread):
    def __init__(self, connect: Callable[[], Any]) -> None:
        super().__init__(name="sky-eyes", daemon=True)
        self._connect, self.jobs = connect, queue.SimpleQueue()
        self.current: _Job | None = None
        self.connected, self.dead = threading.Event(), False
        self.start()

    def run(self) -> None:
        try:
            automation = self._connect()
        except Exception:
            log.exception("UI Automation won't start")
            self.dead = True
            automation = None
        self.connected.set()
        while (job := self.jobs.get()) is not None:         # COM is never shut down: that isn't safe halfway through
            job.started.set()
            if automation is not None and not job.pointless:
                try:
                    job.result, job.failed = job.work(automation), False
                except Exception as error:                  # the window closed meanwhile, or the program refused
                    log.info("could not read the controls: %s", error)
            job.done.set()


class Reader:
    """Lists controls without ever getting stuck. Begin, do something else, finish."""

    def __init__(self, limit: float = LIMIT, connect: Callable[[], Any] = Automation) -> None:
        self.limit, self._connect = limit, connect
        self._worker: _Worker | None = None
        self._skip: dict[int, int] = {}                     # windows that hung, and how many looks to leave them alone

    def warm_up(self) -> None:
        """Load UI Automation in the background, so the first look doesn't have to wait for it."""
        self._get_worker()

    def _get_worker(self) -> _Worker:
        worker = self._worker
        busy = worker and worker.current and not worker.current.done.is_set()
        if busy:
            worker.current.pointless = True
        if worker and (worker.dead or (busy and worker.connected.is_set())):
            worker.jobs.put(None)                           # broken or stuck: it leaves when it can
            worker = None
        if worker is None:
            worker = self._worker = _Worker(self._connect)
        return worker

    def _send(self, work: Callable[[Automation], Any]) -> _Job:
        worker = self._get_worker()
        worker.current = job = _Job(work)
        worker.jobs.put(job)
        return job

    def begin(self, layers: list[tuple[int, str, Rect]]) -> _Job | None:
        """Start listing. The last layer is the window itself. None when it isn't worth trying now."""
        handle = layers[-1][0]
        if handle in self._skip:
            self._skip[handle] -= 1
            if self._skip[handle] <= 0:
                del self._skip[handle]
            return None
        if user32.IsHungAppWindow(handle):
            return None
        return self._send(lambda automation: automation.list(layers))

    def finish(self, job: _Job | None, handle: int, control: Control) -> list[Raw] | None:
        """What it found, or None when the window was too slow or refused."""
        if job is None:
            return None
        if not self._wait(job.started, 20, control):        # the very first time, Windows has some preparing to do
            return None
        if not self._wait(job.done, self.limit, control):
            log.info("window %x was too slow", handle)
            self._skip[handle] = 3
            return None
        return None if job.failed else job.result

    def at(self, x: int, y: int, control: Control) -> tuple[Raw | None, bool]:
        """(what is under this point, whether Windows answered at all)."""
        job = self._send(lambda automation: automation.at(x, y))
        if not self._wait(job.started, 5, control) or not self._wait(job.done, POINT_LIMIT, control):
            return None, False
        return job.result, not job.failed

    def read(self, handle: int, control: Control) -> str:
        """The text of the window's page or document, or "" when there is none or it takes too long."""
        if user32.IsHungAppWindow(handle):
            return ""
        job = self._send(lambda automation: automation.read(handle))
        if not self._wait(job.started, 5, control) or not self._wait(job.done, 6, control) or job.failed:
            return ""
        return job.result

    def at_cursor(self, handle: int, control: Control, back: int = 1) -> Cursor:
        if user32.IsHungAppWindow(handle):
            return Cursor()
        job = self._send(lambda automation: automation.at_cursor(back))
        if not self._wait(job.started, 5, control) or not self._wait(job.done, 1.5, control) or job.failed:
            return Cursor()
        return job.result

    def reveal(self, handle: int, text: str, spot: tuple[int, int], down: bool, control: Control) -> bool:
        """Whether the program scrolled to something with this text by itself."""
        if user32.IsHungAppWindow(handle):
            return False
        job = self._send(lambda automation: automation.reveal(handle, text, spot, down))
        return (self._wait(job.started, 5, control) and self._wait(job.done, 3, control) and not job.failed
                and bool(job.result))

    @staticmethod
    def _wait(event: threading.Event, seconds: float, control: Control) -> bool:
        end = time.monotonic() + seconds
        while not event.wait(0.03):
            control.check()
            if time.monotonic() > end:
                return False
        return True
