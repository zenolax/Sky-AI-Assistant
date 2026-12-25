"""Shared types. Everything the parts of Sky say to each other goes through here.

Pixels are always physical pixels in virtual-desktop coordinates (they can be negative on a
monitor left of the main one). "Grid" coordinates are 0-1000 across the current monitor, which
is what the model speaks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, NamedTuple, Protocol


class Interrupted(Exception):
    """The user stopped or paused the task. Raised between small steps; look at Control to see which."""


class Stopped(Exception):
    """The user stopped the task for good."""


class DesktopError(Exception):
    """An action could not be carried out. The message is plain English, shown to the model and the user."""


class BrainError(Exception):
    """The model can't be reached or keeps answering nonsense. The message is plain English for the user."""


class Rect(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    def overlap(self, other: "Rect") -> "Rect | None":
        r = Rect(max(self.left, other.left), max(self.top, other.top),
                 min(self.right, other.right), min(self.bottom, other.bottom))
        return r if r.width > 0 and r.height > 0 else None


@dataclass(frozen=True)
class Element:
    """One control or piece of text on screen."""
    id: int                 # from 1 up; only means something for the Screen it came with
    role: str               # "button", "edit", "link", "checkbox", "tab", "menu item", "list item", "text", ...
    name: str               # visible or accessible label, one line, at most 100 characters
    rect: Rect              # visible part, physical pixels
    value: str = ""         # what an edit box holds or a combo box shows, at most 200 characters; always "" for passwords
    state: str = ""         # comma separated: checked, unchecked, selected, expanded, collapsed, disabled; editable for a
                            # web page one can type into; unreadable for a box that won't say what it holds
    focused: bool = False
    password: bool = False
    clickable: bool = True  # False for plain text


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    app: str                # program file name in lower case, e.g. "notepad.exe"
    rect: Rect
    kind: str = ""          # Win32 class name, e.g. "#32770" for a classic dialog
    elevated: bool = False  # runs as administrator while Sky does not, so Windows blocks our input


_TERMINALS = {"windowsterminal", "wt", "openconsole", "cmd", "powershell", "powershell_ise", "pwsh", "conhost", "bash", "wsl",
              "wslhost", "ubuntu", "debian", "mintty", "git-bash", "alacritty", "wezterm-gui", "hyper", "tabby", "putty",
              "kitty", "mobaxterm", "conemu", "conemu64", "cmder", "warp", "termius", "securecrt", "xshell", "nu"}
_TERMINAL_KINDS = {"consolewindowclass", "cascadia_hosting_window_class", "mintty", "putty", "kitty", "virtualconsoleclass"}


# These have a terminal in them somewhere, or show another computer, which may be showing one.
_MAY_HAVE_ONE = {"code", "code - insiders", "cursor", "windsurf", "vscodium", "antigravity", "kiro", "zed", "fleet", "devenv", "pycharm64", "idea64", "webstorm64", "phpstorm64", "clion64", "goland64", "rider64",
                 "rubymine64", "rustrover64", "datagrip64", "dataspell64", "studio64", "eclipse", "rstudio", "positron", "spyder", "sublime_text", "mstsc", "msrdc", "msrdcw", "anydesk", "teamviewer", "rustdesk", "parsecd",
                 "vmware", "vmplayer", "vmconnect", "virtualboxvm", "vncviewer", "moonlight", "nomachine", "windowssandboxclient", "windowssandboxremotesession"}


def is_terminal(app: str, kind: str = "") -> bool:
    """Whether a window takes commands. There even Ctrl+C means something else."""
    return app.removesuffix(".exe") in _TERMINALS or kind.lower() in _TERMINAL_KINDS


def copies(app: str, kind: str = "") -> bool:
    """Whether Ctrl+C can only copy there. In a terminal it stops the program that runs in it."""
    return not is_terminal(app, kind) and app.removesuffix(".exe") not in _MAY_HAVE_ONE


@dataclass(frozen=True)
class Screen:
    """What the desktop looked like at one moment."""
    window: Window | None                   # the window in front; never one of ours
    windows: tuple[Window, ...] = ()        # other visible windows, front to back; never ours
    elements: tuple[Element, ...] = ()      # of the front window and its menus, in reading order, ids 1..n
    monitor: Rect = Rect(0, 0, 0, 0)        # the monitor the front window is on
    jpeg: bytes | None = None               # picture of that monitor, or None when not asked for
    fingerprint: bytes = b""                # tiny greyscale version of the monitor, for changed(); blank where no window is
    elements_ok: bool = True                # False when Windows couldn't list the controls in time
    blocked: str = ""                       # set when no program may touch the screen (admin prompt, lock screen)
    view: Rect | None = None                # what the picture shows, when that is less than the whole monitor

    @property
    def area(self) -> Rect:
        """What the picture covers, and with it what the grid runs across."""
        return self.view or self.monitor

    def element(self, id: int) -> Element | None:
        return next((e for e in self.elements if e.id == id), None)

    def to_pixels(self, x: float, y: float) -> tuple[int, int]:
        """Grid 0-1000 to physical pixels, always inside the picture."""
        m = self.area
        px = m.left + round(min(max(x, 0), 1000) / 1000 * m.width)
        py = m.top + round(min(max(y, 0), 1000) / 1000 * m.height)
        return min(px, m.right - 1), min(py, m.bottom - 1)

    def to_grid(self, px: int, py: int) -> tuple[int, int]:
        m = self.area
        if not m.width or not m.height:
            return 0, 0
        return (min(max(round((px - m.left) / m.width * 1000), 0), 1000),
                min(max(round((py - m.top) / m.height * 1000), 0), 1000))


@dataclass(frozen=True)
class Facts:
    """What the judge has to know about a file or a link before it can decide. Paths are where they really lead, with /."""
    paths: tuple[str, ...] = ()         # what it is about; several for "desktop/*.png"
    target: str = ""                    # for copying and moving: where it ends up, or the folder when it is several
    exists: bool = False                # for writing: whether there is something already
    folder: bool = False                # whether it is a folder
    found: bool = False         # an address that came out of a search on the web, just as it is
    size: int = 0                       # how much is in it now
    own: tuple[str, ...] = ()           # the user's own folders: desktop, documents, downloads and so on
    ours: tuple[str, ...] = ()          # Sky's own folders
    opens_with: str = ""                # for a link into a program: which one


FINGERPRINT_SIZE = (160, 90)


def changed(before: bytes, after: bytes) -> bool:
    """Whether two fingerprints show a visible difference. Ignores a blinking text cursor."""
    if len(before) != len(after):
        return True
    return sum(abs(a - b) > 12 for a, b in zip(before, after)) >= 3


class Mood(str, Enum):
    """What the orb is feeling."""
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    ASKING = "asking"
    PAUSED = "paused"
    DONE = "done"
    ERROR = "error"
    LOADING = "loading"


@dataclass(frozen=True)
class Approval:
    """Something the user has to say yes to before it happens."""
    title: str      # a question, e.g. 'Press "Send" in Discord?'
    detail: str     # exactly what will happen, e.g. the text about to be sent
    yes: str        # label of the yes button, e.g. "Send it"
    kind: str       # "send", "pay", "delete", "install", "run", "allow", "system", "web", "step"


@dataclass(frozen=True)
class Outcome:
    status: str     # "done", "stopped", "failed", or "ignored" when it was overheard and not meant for us
    text: str       # one or two sentences for the user
    steps: int = 0
    seconds: float = 0.0
    tokens: int = 0     # what it took of the user's plan: everything new that was sent, and the answers
    thoughts: int = 0   # how often the brain was asked
    small: bool = False # nothing to talk about: anybody can see or hear that it was done


def says(text: str, wanted: str) -> bool:
    """Whether a text has these words in it, as whole words: "Row 6" is not in "Row 60"."""
    return bool(re.search(rf"(?<!\w){re.escape(plain(wanted))}(?!\w)", plain(text)))


def plain(text: str) -> str:
    """How a name reads, without what only decorates it: "&Save as…" is "save as"."""
    return re.sub(r"[&:….*]", "", " ".join(text.split())).strip().casefold()


class Desktop(Protocol):
    """Eyes and hands. Every method may raise DesktopError, or Interrupted when Control says so."""
    def look(self, picture: bool, whole: bool = False) -> Screen: ...   # a small window fills the picture, unless whole
    def read(self) -> str: ...                                          # all text of the page or document in front, "" if none
    def selected(self, copy: bool = False) -> str: ...                  # the text that is marked there. copy: if need be by Ctrl+C
    def settle(self, timeout: float = 1.5, least: float = 0.2, beside: Rect | None = None) -> None: ...    # wait until
                                    # something came of the last action, elsewhere than at `beside`, and things are still
    def element_at(self, x: int, y: int) -> Element | None: ...         # id is 0; None when unknown
    def front_handle(self) -> int: ...                                  # the window in front, quickly; 0 for none or ours
    def click(self, x: int, y: int, button: str = "left", count: int = 1, window: int = 0) -> None: ...
    def drag(self, x1: int, y1: int, x2: int, y2: int, window: int = 0) -> None: ...
    def scroll(self, x: int, y: int, direction: str, notches: int) -> None: ...   # up, down, left, right
    def reveal(self, text: str, spot: tuple[int, int], down: bool) -> bool: ...   # has the program itself scroll to that
    def type_text(self, text: str, window: int = 0, clear: bool = False) -> None: ...   # "\n" is Enter, "\t" is Tab
    def press(self, keys: str, window: int = 0) -> None: ...            # "ctrl+s", "enter", "alt+tab"
    # With a window, all of these raise DesktopError unless that very window is in front.
    def open_app(self, name: str) -> str: ...                           # returns the name of what was opened or focused
    def has_app(self, name: str) -> str: ...                            # its real name if there is no doubt which one, or ""
    def open_url(self, url: str) -> None: ...
    def facts(self, action: Any) -> Facts: ...                          # what the judge has to know about a file or a link
    def direct(self, action: Any) -> tuple[str, str]: ...               # do it without the interface: how it went, what came out
    def switch_to(self, title: str) -> str: ...                         # returns the full title of the window


class Listener(Protocol):
    """How the agent talks to the user. Called on the agent's thread."""
    def on_mood(self, mood: Mood, text: str) -> None: ...
    def on_target(self, rect: Rect, label: str) -> None: ...            # about to touch this spot
    def on_dance(self, on: bool) -> None: ...                           # the ball dances from now on, or stops
    def approve(self, approval: Approval) -> bool: ...                  # blocks; raises Interrupted if stopped
    def ask(self, question: str) -> str: ...                            # blocks; raises Interrupted if stopped
