"""Files and folders without the File Explorer. Nothing is ever lost here: what gets replaced or thrown away goes to the
Recycle Bin, and nothing that exists is written over by copying or moving. What needs a yes is the judge's business.
"""
from __future__ import annotations

import ctypes
import fnmatch
import logging
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
import zipfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .. import config
from ..contracts import DesktopError, Facts

log = logging.getLogger("sky.hands")

PLACES = {      # the user's own folders, wherever Windows or OneDrive has put them
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}", "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}", "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}", "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}", "home": ""}
MOST_TEXT = 12_000          # characters handed over at once
MOST_HANDED = 40            # files somebody drops on us that are told apart
MOST_BYTES = 8_000_000
MOST_THINGS = 200           # files moved or thrown away at once; the user has to be able to look over the list
SKIP = {"node_modules", "appdata", "$recycle.bin", "system volume information", "windows", "program files", "program files (x86)",
        "programdata", "__pycache__", "venv", "site-packages"}
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?$", re.I)


def known_folder(name: str) -> str:
    home = os.path.expanduser("~")
    if name == "home" or sys.platform != "win32":
        return home if name == "home" else os.path.join(home, name.capitalize())
    ole32, shell32 = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32")
    guid, found = (ctypes.c_byte * 16)(), ctypes.c_void_p()
    ole32.CLSIDFromString(ctypes.c_wchar_p(PLACES[name]), ctypes.byref(guid))
    try:
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(found)) != 0 or not found.value:
            raise DesktopError(f"Windows doesn't say where your {name} folder is.")
        return ctypes.wstring_at(found.value)
    finally:
        ole32.CoTaskMemFree(found)


class Files:
    def __init__(self, check: Callable[[], None] = lambda: None, folder: Callable[[str], str] = known_folder,
                 bin_it: Callable[[str], None] | None = None) -> None:
        self._check, self._folder = check, folder       # check raises when the user stops us
        self._bin = bin_it or (lambda path: recycle(path, check))
        self._judged: tuple[tuple[str, str, str], Facts] | None = None

    # --- where ---

    def place(self, said: str) -> Path:
        """The path somebody means: "desktop/notes.txt", "~/x" or a full one."""
        text = "".join(c for c in said.strip().strip('"') if unicodedata.category(c) not in ("Cc", "Cf")).replace("\\", "/")
        if text.startswith("//"):
            raise DesktopError("I stay away from network paths. Only files on this PC.")
        first, _, rest = text.partition("/")
        if first.lower() in PLACES or first == "~":
            text = self._folder("home" if first == "~" else first.lower()) + "/" + rest
        path = Path(os.path.normpath(text))
        if not path.is_absolute():
            raise DesktopError(f'Say where "{said[:80]}" is, like desktop/{first or "notes.txt"} or C:/folder/file.txt.')
        for part in path.parts[1:]:
            if re.search(r'[<>:"|?*]', part) or _RESERVED.match(part) or part != part.rstrip(". ") and part not in ("..",):
                raise DesktopError(f'"{part[:60]}" is no name for a file.')
        return path

    def facts(self, how: str, said: str, to: str) -> Facts:
        """What the judge has to know: the real places, without shortcuts, and what is there already."""
        self._judged = (how, said, to), (found := self._facts(how, said, to))
        return found

    def _facts(self, how: str, said: str, to: str) -> Facts:
        own = tuple(_real(Path(self._folder(name))) for name in PLACES if name != "home")
        if how == "find":
            return Facts((_real(self.place(to)),) if to.strip() else (), own=own, ours=OURS)
        if how in ("copy", "move", "trash"):
            sources = self._all(said)
            target = self._targets(sources, to) if how != "trash" else []
            return Facts(tuple(_real(p) for p in sources), _real(target[0] if len(target) == 1 else target[0].parent) if target else "",
                         folder=any(p.is_dir() for p in sources), own=own, ours=OURS)
        path = self.place(said)
        size = path.stat().st_size if how in ("write", "append") and path.is_file() else 0
        return Facts((_real(path),), exists=os.path.lexists(path), folder=path.is_dir(), size=size, own=own, ours=OURS)

    def _all(self, said: str) -> list[Path]:
        """Everything a path stands for: one thing, or all that fits "desktop/*.png"."""
        folder, _, last = said.strip().strip('"').replace("\\", "/").rpartition("/")
        if not re.search(r"[*?]", last):
            return [self._there(said)]
        if not folder:
            raise DesktopError(f'Say where "{said[:80]}" is, like desktop/{last}.')
        found = sorted(Path(e.path) for e in _entries(self._there(folder)) if fnmatch.fnmatch(e.name.lower(), last.lower()) and not _hidden(e))
        if not found:
            raise DesktopError(f"Nothing in {folder} fits {last}.")
        if len(found) > MOST_THINGS:
            raise DesktopError(f"That is {len(found)} things at once, which is too many to look over. Take fewer.")
        return found

    def _targets(self, sources: list[Path], to: str) -> list[Path]:
        """Where each of them ends up. A place without an ending, like "pictures/holiday", is a folder for the files."""
        target = self.place(to)
        into = (len(sources) > 1 or to.strip().endswith(("/", "\\")) or target.is_dir() and not _same(sources[0], target)
                or bool(sources[0].suffix) and not re.search(r"\.\d*[^\W\d]\w*$", target.name) and not sources[0].is_dir())
        return [target / source.name for source in sources] if into else [target]

    def _there(self, said: str) -> Path:
        path = self.place(said)
        if not os.path.lexists(path):
            near = [entry.name for entry in _entries(path.parent) if path.stem.lower()[:4] in entry.name.lower()][:5] if path.parent.is_dir() else []
            raise DesktopError(f"There is no {path.as_posix()}." + (f" Something like it: {', '.join(near)}." if near else ""))
        return path

    # --- what ---

    def do(self, how: str, said: str, to: str) -> tuple[str, str]:
        """Returns what to say about it, and the text that came out of it, if any."""
        judged, self._judged = self._judged, None
        if judged and judged[0] == (how, said, to) and judged[1] != self._facts(how, said, to):
            raise DesktopError("Something changed there in the meantime, so nothing was done. Look again.")
        try:
            return {"read": self._read, "list": self._list, "find": self._find, "write": self._write, "append": self._append,
                    "folder": self._new_folder, "copy": self._copy, "move": self._move, "trash": self._trash}[how](said, to)
        except PermissionError:
            raise DesktopError("Windows doesn't let me: it's in use, or it isn't yours to change.") from None
        except OSError as error:
            log.info("file %s: %s", how, type(error).__name__)
            raise DesktopError(f"That didn't work: {error.strerror or type(error).__name__}.") from None

    def _read(self, said: str, _to: str) -> tuple[str, str]:
        path = self._there(said)
        if path.is_dir():
            return self._list(said, "")
        if path.stat().st_size > MOST_BYTES:
            raise DesktopError(f"{path.name} is too big to read. Open it instead.")
        text = _text_of(path)
        if text is None:
            raise DesktopError(f"{path.name} isn't a text file. Open it and look at it instead.")
        rest = len(text) - MOST_TEXT
        return f"{len(text):,} characters", f"{path.as_posix()}:\n{text[:MOST_TEXT]}" + (f"\n[… and {rest:,} more characters]" if rest > 0 else "")

    def _list(self, said: str, _to: str) -> tuple[str, str]:
        path = self._there(said)
        if not path.is_dir():
            raise DesktopError(f"{path.name} is a file, not a folder.")
        entries = sorted((e for e in _entries(path) if not _hidden(e)), key=lambda e: (not _is_folder(e), -_when(e)))
        lines = [_line(e, e.name) for e in entries[:200]] + ([f"and {len(entries) - 200} more"] if len(entries) > 200 else [])
        return f"{len(entries)} things in it", f"{path.as_posix()}, folders first, then the newest files:\n" + ("\n".join(lines) or "It is empty.")

    def _find(self, said: str, to: str) -> tuple[str, str]:
        words, end = said.lower().split(), time.monotonic() + 6
        roots = [self._there(to)] if to.strip() else [Path(self._folder(name)) for name in PLACES if name != "home"]
        found, seen, todo = [], set(), [r for r in roots if r.is_dir()]
        while todo and time.monotonic() < end and len(found) < 500:
            self._check()
            folder = todo.pop(0)
            if (real := _real(folder)) in seen:
                continue
            seen.add(real)
            for entry in _entries(folder):
                if _hidden(entry) or entry.name.lower() in SKIP:
                    continue
                name = entry.name.lower()
                if fnmatch.fnmatch(name, said.lower()) if re.search(r"[*?]", said) else all(word in name for word in words):
                    found.append(entry)
                if _is_folder(entry):
                    todo.append(Path(entry.path))
        found.sort(key=_when, reverse=True)
        late = " I ran out of time, so there may be more." if todo else ""
        text = "\n".join(_line(e, e.path.replace("\\", "/")) for e in found[:40]) + (f"\nand {len(found) - 40} more" if len(found) > 40 else "")
        return f"{len(found) or 'nothing'} found.{late}", f'Files with "{said}" in the name, newest first:\n{text}' if found else ""

    def _write(self, said: str, text: str) -> tuple[str, str]:
        path = self.place(said)
        if path.is_dir():
            raise DesktopError(f"{path.name} is a folder.")
        path.parent.mkdir(parents=True, exist_ok=True)
        old = path.exists()
        if old:
            self._bin(str(path))
        with open(path, "x", encoding="utf-8", newline="\r\n" if sys.platform == "win32" else None) as file:
            file.write(text)
        return f"written to {path.as_posix()}" + (", the old one is in the Recycle Bin" if old else ""), ""

    def _append(self, said: str, text: str) -> tuple[str, str]:
        path = self.place(said)
        if not path.exists():
            return self._write(said, text)
        old = _text_of(path) if path.is_file() and path.stat().st_size <= MOST_BYTES else None
        if old is None or path.suffix.lower() == ".docx":
            raise DesktopError(f"I can only add to text files, and {path.name} isn't one.")
        start = path.read_bytes()[:3]
        coding = "utf-16" if start[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
        with open(path, "a", encoding=coding + ("-le" if start[:2] == b"\xff\xfe" else "-be") if coding == "utf-16" else coding,
                  newline="\r\n" if sys.platform == "win32" else None) as file:
            file.write(("\n" if old and not old.endswith("\n") else "") + text)
        return f"added to {path.as_posix()}", ""

    def _new_folder(self, said: str, _to: str) -> tuple[str, str]:
        path = self.place(said)
        if path.is_dir():
            return "it was there already", ""
        path.mkdir(parents=True)
        return f"made {path.as_posix()}", ""

    def _copy(self, said: str, to: str) -> tuple[str, str]:
        def one(a: str, b: str) -> str:
            self._check()
            return shutil.copy2(a, b)
        pairs = self._pairs(said, to)
        for source, target in pairs:
            shutil.copytree(source, target, copy_function=one) if source.is_dir() else one(str(source), str(target))
        return _went("copied", pairs), ""

    def _move(self, said: str, to: str) -> tuple[str, str]:
        pairs = self._pairs(said, to)
        for source, target in pairs:
            self._check()
            shutil.move(str(source), str(target))
        return _went("moved", pairs), ""

    def _pairs(self, said: str, to: str) -> list[tuple[Path, Path]]:
        """What goes where. Nothing is touched yet, so either all of it can be done or none is."""
        sources = self._all(said)
        pairs = list(zip(sources, self._targets(sources, to)))
        for source, target in pairs:
            if os.path.lexists(target) and not (_same(source, target) and source.name != target.name):      # only the capitals change
                raise DesktopError(f"There is already something called {target.name} there. Pick another name or place.")
            if source.is_dir() and (target == source or source in target.parents):
                raise DesktopError("A folder can't go into itself.")
        pairs[0][1].parent.mkdir(parents=True, exist_ok=True)
        return pairs

    def _trash(self, said: str, _to: str) -> tuple[str, str]:
        paths = self._all(said)
        for path in paths:
            self._check()
            self._bin(str(path))
        return (f"{paths[0].name} is" if len(paths) == 1 else f"{len(paths)} things are") + " in the Recycle Bin", ""


def recycle(path: str, check: Callable[[], None] = lambda: None) -> None:
    """Into the Recycle Bin, or not at all. Windows asks the user when something is too big for it, or lies on a drive
    that has none, so it gets a thread of its own to wait on."""
    failed: list[int] = []
    thread = threading.Thread(target=lambda: failed.append(_recycle(path)), name="sky-bin", daemon=True)
    thread.start()
    while thread.is_alive():
        thread.join(0.05)
        check()
    if failed != [0] or os.path.lexists(path):
        raise DesktopError("Windows wouldn't put that in the Recycle Bin, so I left it alone.")


def _recycle(path: str) -> int:
    class Operation(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("func", ctypes.c_uint), ("source", ctypes.c_void_p), ("target", ctypes.c_void_p),
                    ("flags", ctypes.c_ushort), ("aborted", ctypes.c_int), ("names", ctypes.c_void_p), ("title", ctypes.c_void_p)]
    names = ctypes.create_unicode_buffer(path + "\0")           # a list of paths, so it ends with two zeros
    # 3 = delete; undo it from the bin, ask nothing, show nothing, and warn when it would really be gone
    job = Operation(None, 3, ctypes.addressof(names), None, 0x40 | 0x10 | 0x4 | 0x400 | 0x4000, 0, None, None)
    ctypes.WinDLL("ole32").CoInitializeEx(None, 2 | 4)          # the shell wants an apartment of its own
    try:
        return ctypes.WinDLL("shell32").SHFileOperationW(ctypes.byref(job)) or job.aborted
    finally:
        ctypes.WinDLL("ole32").CoUninitialize()


# --- little tools ---

def _real(path: Path) -> str:
    """Where a path really leads, with /."""
    try:
        found = os.path.realpath(path)
    except OSError:
        found = str(path)
    return found.removeprefix("\\\\?\\").replace("\\", "/").rstrip("/")


def _same(a: Path, b: Path) -> bool:
    return a.parent == b.parent and a.name.lower() == b.name.lower()


def _went(how: str, pairs: list[tuple[Path, Path]]) -> str:
    return f"{how} to {pairs[0][1].as_posix()}" if len(pairs) == 1 else f"{how} {len(pairs)} things to {pairs[0][1].parent.as_posix()}"


OURS = tuple(dict.fromkeys(_real(folder) for folder in (config.HOME, Path(__file__).resolve().parents[2])))


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as found:
            return list(found)
    except OSError:
        return []


def _is_folder(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def _hidden(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.name.startswith(".") or bool(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & 6)     # hidden, system
    except OSError:
        return True


def _when(entry: os.DirEntry[str]) -> float:
    try:
        return entry.stat(follow_symlinks=False).st_mtime
    except OSError:
        return 0.0


def _line(entry: os.DirEntry[str], name: str) -> str:
    if _is_folder(entry):
        return f"{name}/"
    try:
        info = entry.stat(follow_symlinks=False)
    except OSError:
        return name
    size, unit = float(info.st_size), "B"
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            break
        size /= 1024
    return f"{name}, {size:.0f} {unit}, {datetime.fromtimestamp(info.st_mtime):%Y-%m-%d %H:%M}"


def _text_of(path: Path) -> str | None:
    """The text in a file, or None when it isn't one."""
    if path.suffix.lower() == ".docx":
        try:
            with zipfile.ZipFile(path) as package:
                if package.getinfo("word/document.xml").file_size > MOST_BYTES * 4:
                    return None
                body = package.read("word/document.xml").decode("utf-8", "replace")
        except (zipfile.BadZipFile, KeyError):
            return None
        body = re.sub(r"</w:p>|<w:br[^>]*/>", "\n", re.sub(r"<w:tab[^>]*/>", "\t", body))
        body = re.sub(r"<[^>]+>", "", body)
        for name, sign in (("lt", "<"), ("gt", ">"), ("quot", '"'), ("apos", "'"), ("amp", "&")):
            body = body.replace(f"&{name};", sign)
        return body.strip()
    raw = path.read_bytes()
    for start, coding in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(start):
            return raw.decode(coding, "replace").replace("\r\n", "\n")
    if b"\0" in raw[:8000]:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    if sum(unicodedata.category(c) == "Cc" and c not in "\n\r\t\f\x1b" for c in text[:4000]) > 20:
        return None
    return text.replace("\r\n", "\n")


def handed(paths: list[str]) -> str:
    """What somebody has dropped on us, one line each."""
    lines = []
    for path in map(Path, paths[:MOST_HANDED]):
        try:
            what = "a folder" if path.is_dir() else f"{max(path.stat().st_size, 1) / 1000:,.0f} KB"
        except OSError:
            what = "can't be opened"
        lines.append(f"{path.as_posix()} ({what})")
    return "\n".join(lines + [f"and {len(paths) - MOST_HANDED} more next to them"] * (len(paths) > MOST_HANDED))
