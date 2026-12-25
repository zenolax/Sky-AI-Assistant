"""Finding, starting and switching to programs by the names people use for them."""
from __future__ import annotations

import ctypes
import difflib
import json
import logging
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from ..contracts import DesktopError, Window
from ..control import Control
from . import windows
from .win32 import DWORD, SHELLEXECUTEINFOW, kernel32, ole32, prepare_com, shell32, shlwapi, user32

log = logging.getLogger("sky.hands")

APPS_FOLDER = "shell:AppsFolder"
# In every Windows, in case the Start menu has them under another name.
BUILT_IN = {
    "File Explorer": r"%SystemRoot%\explorer.exe", "Settings": "ms-settings:",
    "Notepad": r"%SystemRoot%\System32\notepad.exe", "Calculator": r"%SystemRoot%\System32\calc.exe",
    "Paint": r"%SystemRoot%\System32\mspaint.exe", "Command Prompt": r"%SystemRoot%\System32\cmd.exe",
    "Windows PowerShell": r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe",
    "Task Manager": r"%SystemRoot%\System32\taskmgr.exe", "Control Panel": r"%SystemRoot%\System32\control.exe",
}
ALSO_CALLED = {
    "vscode": "visual studio code", "vs code": "visual studio code", "code": "visual studio code",
    "explorer": "file explorer", "windows explorer": "file explorer", "files": "file explorer",
    "my computer": "file explorer", "this pc": "file explorer", "cmd": "command prompt",
    "system settings": "settings", "windows settings": "settings", "pc settings": "settings", "mspaint": "paint",
    "ms paint": "paint", "taskmgr": "task manager", "regedit": "registry editor", "winword": "word",
    "snip": "snipping tool", "store": "microsoft store", "app store": "microsoft store", "obs": "obs studio",
    "unreal": "epic games launcher", "gimp": "gnu image manipulation program",
}
MAKERS = {"microsoft", "google", "mozilla", "adobe", "windows", "apple", "autodesk", "jetbrains", "nvidia", "ms", "the"}
GENERIC = {"app", "application", "program", "software", "browser", "editor", "launcher", "client", "desktop", "game",
           "please", "my", "a", "an", "window"} | MAKERS
NEW = re.compile(r"^(?:(?:a|an|the)\s+)?(?:new|another|second|fresh)\s+(.+?)(?:\s+(?:window|instance))?$|"
                 r"^(.+?)\s+(?:in\s+a\s+new\s+window|\(new(?:\s+window)?\)|new\s+window)$", re.IGNORECASE)
# Names of apps in their own right, so "photos" must not end up in Photoshop, or "word" in WordPad.
WHOLE = {"photo", "photos", "word", "paint", "note", "notes", "mail", "maps", "store", "power", "clock", "camera"}
REMOVERS = re.compile(r"\b(uninstall\w*|deinstall\w*|désinstaller|remove|repair)\b", re.IGNORECASE)
SEPARATOR = re.compile(r"\s+[-–—|]\s+")
EXPLORER_WINDOWS = ("CabinetWClass", "ExploreWClass")
# The judge knows more of them. These start programs or scripts, so they stay shut here as well, whoever asks.
NO_LINKS = {"file", "javascript", "vbscript", "data", "about", "shell", "search", "search-ms", "ms-msdt", "ms-officecmd", "ms-appinstaller", "ldap", "mk", "res"}


@dataclass(frozen=True)
class App:
    name: str
    launch: str         # what ShellExecute gets
    id: str = ""        # AppUserModelID: a package name, or often the path of the program


# --- names --------------------------------------------------------------------------------------------

def words(text: str) -> list[str]:
    """Lower case, no accents, split at everything but letters, digits, + and #."""
    flat = unicodedata.normalize("NFKD", text.replace("ß", "ss"))
    flat = "".join(c for c in flat if not unicodedata.combining(c)).casefold()
    return re.findall(r"[^\W_]+(?:\.\d+\w*)*[+#]*|[+#]+", flat)


def _is_version(word: str) -> bool:
    return bool(re.fullmatch(r"v?\d[\w.]*|x64|x86|bit|beta|lts", word))


def _alike(a: str, b: str) -> float:
    """How well a word somebody said fits a word in a name. 0 when it doesn't."""
    if a == b:
        return 1.0
    if len(a) >= 3 and b.startswith(a) and a not in WHOLE:
        return 0.9                                      # calc, Calculator
    if len(b) >= 4 and a.startswith(b) and len(a) - len(b) <= 2:
        return 0.85                                     # photos, Photo
    if len(a) >= 5 and len(b) >= 5 and a[0] == b[0]:
        close = difflib.SequenceMatcher(None, a, b).ratio()
        return 0.8 * close if close >= 0.83 else 0.0    # spotfy, Spotify
    return 0.0


def score(said: str, name: str) -> float:
    """How well a name somebody said fits a program's name, 0 to 1. Every word that means something has to fit."""
    asked, have = words(said), words(name)
    if not asked or not have:
        return 0.0
    if asked == have:
        return 1.0
    if "".join(asked) == "".join(have):
        return 0.99                                     # one note, OneNote
    core = [w for w in asked if w not in GENERIC] or asked
    left = list(have)
    total = 0.0
    n = 0
    while n < len(core):
        word = core[n]
        best = max(left, key=lambda w: _alike(word, w), default="")
        fit = _alike(word, best) if best else 0.0
        if fit:
            left.remove(best)
        else:                                           # initials, vs: Visual Studio; or written as one, 7zip: 7-Zip
            run = next((have[i:j] for i in range(len(have)) for j in range(i + 2, len(have) + 1) if len(word) >= 2
                        and word in ("".join(w[0] for w in have[i:j]), "".join(have[i:j]))), None)
            if not run or not all(w in left for w in run):
                return 0.0
            fit = 0.9
            for w in run:
                left.remove(w)
        total += fit
        n += 1
    extra = sum(0.004 if _is_version(w) else 0.008 if w in GENERIC else 0.04 for w in left if w not in asked)
    skipped = sum(0.01 for w in asked if w in GENERIC and w not in core and w not in have)
    return max(total / len(core) - extra - skipped, 0.01)


def _names_of(app: App) -> list[tuple[str, float]]:
    """The app's name, and what its id gives away: that part is English on every Windows."""
    names = [(app.name, 1.0)]
    if "!" in app.id:
        package = app.id.split("_")[0].split(".")[-1]
        names.append((re.sub(r"(?<=[a-z])(?=[A-Z])", " ", package), 0.9))
    elif app.id.lower().endswith(".exe"):
        names.append((app.id.replace("/", "\\").rsplit("\\", 1)[-1][:-4], 0.88))
    return names


def choose(said: str, apps: list[App]) -> App:
    """The app somebody means. Raises DesktopError when nothing fits, or when it could be either of two."""
    plain, quoted = " ".join(words(said)), clean_quote(said)
    wanted = [said] + ([ALSO_CALLED[plain]] if plain in ALSO_CALLED else [])
    removing = bool(REMOVERS.search(said))
    rated = []
    for app in apps:
        if REMOVERS.search(app.name) and not removing:
            continue
        rated.append((max(score(w, name) * weight for w in wanted for name, weight in _names_of(app)), app))
    rated.sort(key=lambda pair: (-pair[0], len(pair[1].name), pair[1].name))
    if rated and rated[0][0] >= 0.68:
        best = rated[0]
        rivals = [app for points, app in rated[1:4] if best[0] < 0.995 and best[0] - points < 0.035
                  and _base(app.name) != _base(best[1].name)]
        if rivals:
            raise DesktopError(f'"{quoted}" could be "{best[1].name}" or "{rivals[0].name}"; say which one.')
        return best[1]
    near = _near(said, [app.name for _, app in rated])
    raise DesktopError(f'No app called "{quoted}" is installed' + (f"; the closest are {near}." if near else "."))


def _base(name: str) -> str:
    return " ".join(w for w in words(name) if not _is_version(w))


def _near(said: str, names: list[str]) -> str:
    """Up to three similar names, quoted, or nothing."""
    asked = [w for w in words(said) if w not in GENERIC]

    def likeness(name: str) -> float:
        have = [w for w in words(name) if w not in MAKERS]
        whole = difflib.SequenceMatcher(None, " ".join(asked), " ".join(have)).ratio()
        return max([whole] + [_alike(a, b) * 0.95 for a in asked for b in have])

    best = sorted(dict.fromkeys(names), key=likeness, reverse=True)[:3]
    return ", ".join(f'"{name}"' for name in best if likeness(name) >= 0.6)


def wants_new(said: str) -> tuple[bool, str]:
    """'a new notepad window' -> (True, 'notepad')."""
    said = " ".join(said.split())
    match = NEW.match(said)
    return (True, match[1] or match[2]) if match else (False, said)


# --- windows ------------------------------------------------------------------------------------------

def _stem(window: Window) -> str:
    return window.app.removesuffix(".exe")


def _runs(said: str, window: Window) -> bool:
    """Whether what somebody said is the very name of the program behind this window."""
    return window.app != "explorer.exe" and "".join(words(said)) == "".join(words(_stem(window)))


def belongs_to(app: App, window: Window) -> bool:
    """Whether this window is one of the app's. Being unsure counts as no."""
    program = app.id.replace("/", "\\").rsplit("\\", 1)[-1].lower() if app.id.lower().endswith(".exe") else ""
    if window.app == "explorer.exe":
        return "".join(words(app.name)) == "fileexplorer" and window.kind in EXPLORER_WINDOWS
    if "".join(words(app.name)) == "fileexplorer":
        return False
    if program and program == window.app:
        return True
    name = [w for w in words(app.name) if w not in MAKERS and not _is_version(w)]
    if not name:
        return False
    if "".join(name) == "".join(words(_stem(window))):
        return True
    tail = [w for w in words(SEPARATOR.split(window.title)[-1]) if w not in MAKERS and not _is_version(w)]
    return tail == name


def pick_window(said: str, open_windows: list[Window]) -> Window | None:
    """The window somebody means, by title or program. The front one wins a tie."""
    said = " ".join(said.split())
    asked = [w for w in words(said) if w not in GENERIC] or words(said)
    folded, joined = said.casefold(), "".join(words(said))

    def rate(window: Window) -> float:
        title = window.title.casefold()
        if title == folded:
            return 1.0
        if folded and (title.startswith(folded) or title.endswith(folded)):
            return 0.93 if len(folded) > 3 or folded in words(title) else 0.0
        if joined and joined == "".join(words(_stem(window))):
            return 0.92
        if window.kind in EXPLORER_WINDOWS and ALSO_CALLED.get(folded, folded) == "file explorer":
            return 0.92
        if len(folded) > 3 and folded in title:
            return 0.9
        have = words(window.title) + words(_stem(window))
        if asked and all(any(_alike(a, b) >= 0.8 for b in have) for a in asked):
            return 0.85
        if len(title) > 5 and title in folded:
            return 0.8
        name = ALSO_CALLED.get(" ".join(words(said)))
        if name and all(w in have for w in words(name)):
            return 0.8
        close = difflib.SequenceMatcher(None, title, folded).ratio()    # the title moved on: "3 unread", "edited"
        return 0.75 * close if close > 0.75 else 0.0

    best = max(open_windows, key=rate, default=None)                    # max keeps the first of equals
    return best if best and rate(best) >= 0.55 else None


def safe_url(url: str) -> str:
    """An address that is certainly a web page, with nothing in it a program could take for an option."""
    text = "".join(c for c in str(url).strip() if unicodedata.category(c) not in ("Cc", "Cf"))
    if re.fullmatch(r"(?:[\w-]+\.)+[^\W\d_]{2,}(?::\d+)?(?:[/?#].*)?", text):
        text = "https://" + text                                        # just "youtube.com"
    try:
        parts = urlsplit(text)
        good = (parts.scheme.lower() in ("http", "https") and parts.hostname and (parts.port or 1)
                and "\\" not in parts.netloc)
    except ValueError:
        good = False
    if not good or re.search(r"\s", parts.netloc):
        raise DesktopError(f'"{clean_quote(url)}" is not a web address; only http and https pages can be opened.')
    host = parts.netloc if parts.netloc.isascii() else parts.netloc.encode("idna").decode()
    rest = text.split("//", 1)[1][len(parts.netloc):]
    return f"{parts.scheme.lower()}://{host}{quote(rest, safe='%/:=&?~#+!$,;@()*[]._-')}"


def safe_link(link: str) -> str:
    """A link into a program, like spotify:search:abba, with nothing in it that could end the text it gets put into."""
    text = "".join(c for c in str(link).strip() if unicodedata.category(c) not in ("Cc", "Cf"))
    kind, colon, rest = text.partition(":")
    if not colon or not re.fullmatch(r"[a-z][a-z0-9+.-]{1,60}", kind, re.I) or len(text) > 4000 or kind.lower() in NO_LINKS:
        raise DesktopError(f'"{clean_quote(link)}" is not a link I open.')
    return f"{kind.lower()}:{quote(rest, safe='%/:=&?~#+!$,;@()*[]._-')}"


def is_web(url: str) -> bool:
    return bool(re.match(r"https?:", url.strip(), re.I)) or not re.match(r"[a-z][a-z0-9+.-]+:(?!\d+(?:[/?#]|$))", url.strip(), re.I)


def clean_quote(text: str) -> str:
    return windows.clean(str(text), 80)


# --- asking and starting ------------------------------------------------------------------------------

def _shell_folder(folder: str) -> list[App]:
    """What the shell lists in a folder. For shell:AppsFolder that is every app in the Start menu."""
    prepare_com()
    import comtypes.client
    space = comtypes.client.CreateObject("Shell.Application", dynamic=True).NameSpace(folder)
    if not space:
        return []
    items = space.Items()
    found = []
    for n in range(items.Count):
        try:
            item = items.Item(n)
            name, path = item.Name, item.Path
        except Exception as error:                      # one broken entry must not hide the rest
            log.info("skipped an app: %s", error)
            continue
        if name and path:
            found.append(App(windows.clean(name), f"{folder}\\{path}", path))
    return found


def _start_menu() -> list[App]:
    """The same from the shortcut files, should the shell not answer."""
    found = []
    for base in ("ProgramData", "APPDATA"):
        root = Path(os.environ.get(base) or "") / "Microsoft/Windows/Start Menu/Programs"
        if os.environ.get(base) and root.is_dir():
            found += [App(path.stem, str(path)) for path in sorted(root.rglob("*.lnk"))]
    return found


def _games() -> list[App]:
    """What Steam and Epic have installed, whether or not it's in the Start menu."""
    found = []
    for library in _steam_libraries():
        for note in sorted(library.glob("steamapps/appmanifest_*.acf")):
            said = dict(re.findall(r'"(appid|name|StateFlags)"\s+"([^"]*)"', _text(note)))
            if said.get("name") and said.get("appid", "").isdigit() and int(said.get("StateFlags") or 4) & 4 and not re.search(
                    r"redistributable|^proton |steam linux runtime|^steamvr$|dedicated server| sdk$", said["name"], re.I):
                found.append(App(windows.clean(said["name"]), f"steam://rungameid/{said['appid']}"))
    for note in sorted((Path(os.environ.get("ProgramData") or "") / "Epic/EpicGamesLauncher/Data/Manifests").glob("*.item")):
        try:
            said = json.loads(_text(note))
            name, ids = said["DisplayName"], [said.get("CatalogNamespace"), said.get("CatalogItemId"), said["AppName"]]
        except (ValueError, KeyError, TypeError):
            continue
        if name and said.get("bIsApplication", True) and not said.get("bIsIncompleteInstall") and all(
                isinstance(i, str) and re.fullmatch(r"[\w-]+", i) for i in ids):
            found.append(App(windows.clean(name), f"com.epicgames.launcher://apps/{'%3A'.join(ids)}?action=launch&silent=true"))
    return found


def _steam_libraries() -> list[Path]:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            home = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except (ImportError, OSError):
        return []
    others = re.findall(r'"path"\s+"([^"]+)"', _text(home / "steamapps/libraryfolders.vdf"))
    return list(dict.fromkeys([home, *(Path(path.replace("\\\\", "\\")) for path in others)]))


def _text(path: Path) -> str:
    try:
        return path.read_text("utf-8", "replace") if path.stat().st_size < 1_000_000 else ""
    except OSError:
        return ""


def _built_in(have: list[App]) -> list[App]:
    known = {" ".join(words(app.name)) for app in have}
    extra = []
    for name, target in BUILT_IN.items():
        target = os.path.expandvars(target)
        if " ".join(words(name)) not in known and (target.endswith(":") or os.path.exists(target)):
            extra.append(App(name, target, target if target.endswith(".exe") else ""))
    return extra


class Apps:
    def __init__(self, control: Control) -> None:
        self._control = control
        self._apps: list[App] = []
        self._read_at = -1e9
        self._reading: threading.Thread | None = None

    def warm_up(self) -> None:
        """Start reading the list of apps in the background."""
        if self._reading is None or not self._reading.is_alive():
            self._reading = threading.Thread(target=self._read, name="sky-apps", daemon=True)
            self._reading.start()

    def _read(self) -> None:
        try:
            found = _shell_folder(APPS_FOLDER)
        except Exception as error:
            log.info("the shell won't list its apps: %s", error)
            found = []
        found = found or _start_menu()
        try:
            found = [*found, *_games()]
        except Exception as error:                      # whatever is wrong with a game, the rest still counts
            log.info("could not list the games: %s", type(error).__name__)
        found = list({app.name.casefold(): app for app in reversed(found)}.values())
        self._apps = found + _built_in(found)
        self._read_at = time.monotonic()
        log.info("found %d apps", len(self._apps))

    def _refresh(self) -> None:
        self.warm_up()
        end = time.monotonic() + 15
        while self._reading.is_alive() and time.monotonic() < end:
            self._control.sleep(0.05)

    def find(self, said: str) -> App:
        if not self._apps:
            self._refresh()
        try:
            return choose(said, self._apps)
        except DesktopError:
            if time.monotonic() - self._read_at < 5:
                raise
            self._refresh()                             # perhaps it was installed a moment ago
            return choose(said, self._apps)

    def surely(self, said: str) -> str:
        """The name of the one app that is meant, only if there is no doubt and without reading the list first."""
        plain = " ".join(words(said))
        wanted = {plain, " ".join(words(ALSO_CALLED.get(plain, plain)))} if plain else set()
        found = {app.name for app in self._apps if " ".join(words(app.name)) in wanted}
        return found.pop() if len(found) == 1 else ""

    def open(self, said: str) -> str:
        """Start an app, or bring it to the front when it's already open. Returns its name."""
        new, name = wants_new(said)
        if not words(name):
            raise DesktopError("No app name was given.")
        before = windows.visible_windows(minimised=True)
        program = None if new else next((w for w in before if _runs(name, w)), None)
        try:
            app = self.find(name)
        except DesktopError:                            # not in the Start menu, but it may well be running
            if program is None:
                raise
            return self._show(program, program.title)
        if not new:
            running = next((w for w in before if belongs_to(app, w)), None)
            if running:
                return self._show(running, app.name)
            if program:                                 # "unity" is Unity Hub, unless the editor itself is open
                return self._show(program, program.title)
        return self._start(app, {w.handle for w in before})

    def _show(self, window: Window, name: str) -> str:
        if not windows.focus(window.handle):
            raise DesktopError(f'"{name}" is open, but Windows would not bring it to the front.')
        return name

    def _start(self, app: App, before: set[int]) -> str:
        was_front = user32.GetForegroundWindow()
        pid = self._launch(app.launch, app.name)
        end = time.monotonic() + 8
        stranger_since: dict[int, float] = {}
        while time.monotonic() < end:
            self._control.sleep(0.1)
            now = windows.visible_windows()
            fresh = [w for w in now if w.handle not in before]
            mine = next((w for w in fresh
                         if belongs_to(app, w) or (pid and windows.process_of(w.handle)[0] == pid)), None)
            if mine is None:                            # some apps only call their old window back
                front = windows.front_window()
                mine = front if front and front.handle != was_front and belongs_to(app, front) else None
            if mine is None:                            # or open one under a name of their own, such as a splash screen
                for window in fresh:
                    if time.monotonic() - stranger_since.setdefault(window.handle, time.monotonic()) > 1.5:
                        mine = window
                        break
            if mine:
                windows.focus(mine.handle)
                return app.name
            reason = windows.blocked()
            if reason:
                raise DesktopError(reason)
        front = windows.front_window()
        return app.name if front and belongs_to(app, front) else f"{app.name} (still starting, no window yet)"

    def _launch(self, target: str, name: str) -> int:
        """ShellExecute, on a thread of its own because it can wait on a prompt. Returns the process id, or 0."""
        answer: dict[str, int] = {}

        def run() -> None:
            ole32.CoInitializeEx(None, 2 | 4)           # shell extensions want an apartment of their own
            info = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW), lpFile=target, nShow=1)
            info.fMask = 0x40 | 0x100 | 0x400           # give me the process; finish before returning; no error boxes
            if shell32.ShellExecuteExW(ctypes.byref(info)):
                answer["pid"] = kernel32.GetProcessId(info.hProcess) if info.hProcess else 0
                if info.hProcess:
                    kernel32.CloseHandle(info.hProcess)
            else:
                answer["error"] = ctypes.get_last_error()
            ole32.CoUninitialize()

        windows.earn_focus()                            # so that what we start may come to the front
        thread = threading.Thread(target=run, name="sky-launch", daemon=True)
        thread.start()
        end = time.monotonic() + 20
        while thread.is_alive():
            self._control.sleep(0.03)
            if time.monotonic() > end:
                raise DesktopError(windows.blocked() or f"Windows is taking too long to open {name}.")
        if "error" in answer:
            log.info("could not open it: error %d", answer["error"])
            if answer["error"] == 1223:
                raise DesktopError(f"The administrator prompt for {name} was turned down.")
            raise DesktopError(f"Windows could not open {name}.")
        return answer.get("pid", 0)

    def open_url(self, url: str) -> None:
        """Show a web page in the default browser, or open a link into a program, and bring that to the front."""
        web = is_web(url)
        address = safe_url(url) if web else safe_link(url)
        before = {w.handle for w in windows.visible_windows()}
        self._launch(address, "the page" if web else "that link")
        self._until_up(before, _opens("https" if web else address.partition(":")[0]), 6 if web else 5)

    def opener(self, url: str) -> str:
        """What opens a link into a program, "" for a web page. Raises when nothing on this PC does."""
        if is_web(url):
            return ""
        kind = safe_link(url).partition(":")[0]
        name = _asked(kind, 4) or _opens(kind).removesuffix(".exe").capitalize()        # 4 = what the program is called
        if not name and not _is_registered(kind):
            raise DesktopError(f"Nothing on this PC opens {kind}: links. Use the program's window or a web page instead.")
        return windows.clean(name, 40)

    def open_file(self, path: str) -> str:
        """Open a file or a folder with whatever Windows opens it with."""
        name = clean_quote(os.path.basename(path.rstrip("/\\")) or path)
        if not os.path.lexists(path):
            raise DesktopError(f'There is no "{name}" there.')
        folder = os.path.isdir(path)
        before = {w.handle for w in windows.visible_windows()}
        self._launch(os.path.normpath(path), f'"{name}"')
        self._until_up(before, "explorer.exe" if folder else "", 6, name)
        return "opened"

    def _until_up(self, before: set[int], program: str, patience: float, name: str = "") -> None:
        """Wait until something new is in front: a new window, or an old one of that program or with that name in its title."""
        def fits(window: Window) -> bool:
            return bool(program and window.app == program or name and Path(name).stem.casefold() in window.title.casefold())

        started = time.monotonic()
        while (waited := time.monotonic() - started) < patience:
            self._control.sleep(0.1)
            now = windows.visible_windows(minimised=True)
            fresh = [w for w in now if w.handle not in before and w.kind not in windows.DESKTOP]
            up = next((w for w in fresh if fits(w)), None) or (fresh[0] if fresh and waited > 1.5 else None)
            if up is None and waited > 0.3:             # it shows the thing in a window it had open already
                up = next((w for w in now if fits(w) and (program or waited > 1.0)), None)
            if up and windows.focus(up.handle):
                return
            if reason := windows.blocked():
                raise DesktopError(reason)


def _asked(kind: str, what: int) -> str:
    """What Windows says about who opens this kind of link. 2 = the file of the program, 4 = its name."""
    for flags in (0x1000, 0):                           # 0x1000 = "https" is a protocol, so ask for the user's choice
        text, size = ctypes.create_unicode_buffer(1024), DWORD(1024)
        if shlwapi.AssocQueryStringW(flags, what, kind, None, text, ctypes.byref(size)) == 0 and text.value:
            return text.value
    return ""


def _opens(kind: str) -> str:
    """File name of the program that opens this kind of link, in lower case."""
    return _asked(kind, 2).replace("/", "\\").rsplit("\\", 1)[-1].lower()


def _is_registered(kind: str) -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, kind) as key:
            winreg.QueryValueEx(key, "URL Protocol")
            return True
    except (ImportError, OSError):
        return False
