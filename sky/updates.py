"""New versions. Sky asks GitHub whether there is one, but only if the user wants that, and changes nothing without a click.

Which project to ask is written down by packaging/build.py in origin.txt when GitHub builds the download. A copy that somebody built
at home has no such file, and then all of this stays out of sight.

A program can't replace itself while it runs. So the new version is unpacked into a folder of its own inside ours and started there. When
it says that it's well, we leave, and it puts itself into our place: only what comes with Sky, one piece after the other. The user's data
and whatever else is in the folder stays where it is, and if anything goes wrong, the old pieces come back.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from . import __version__, config

log = logging.getLogger("sky.updates")
API, SITE = "https://api.github.com", "https://github.com"
MOST = 1 << 30              # bytes; whatever is bigger than that isn't us
OFFLINE = "I couldn't reach GitHub. Are you online?"
WORK = ".update"            # in our own folder: "new" waits in there, and "old" goes there
TAKE_OVER, FAILED = "--take-over", "--update-failed"
PATIENCE = 30.0             # seconds for a file that somebody else has open
_ALONE = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


class UpdateError(Exception):
    """It didn't work. The message is for the user."""


class News(NamedTuple):
    version: str
    page: str               # what is new, for people to read
    url: str = ""           # the zip
    sha256: str = ""        # and what it has to be like
    size: int = 0


def _facts() -> list[str]:
    try:
        return (Path(__file__).parent / "origin.txt").read_text("utf-8").split()
    except OSError:
        return []


def origin() -> str:
    """ "owner/name" of the project this copy came from, or ""."""
    name = (_facts() or [""])[0]
    return name if re.fullmatch(r"[\w.-]+/[\w.-]+", name) else ""


def fingerprint(folder: Path) -> str:
    """Of all the source in there."""
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*.py"), key=lambda path: path.relative_to(folder).as_posix()):
        digest.update(path.relative_to(folder).as_posix().encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def changed() -> bool:
    """Whether somebody has made this version their own. An update would undo that."""
    return len(facts := _facts()) > 1 and facts[1] != fingerprint(Path(__file__).parent)


def newer(version: str, than: str = __version__) -> bool:
    def parts(text: str) -> tuple[int, ...]:
        return tuple(int(number) for number in re.findall(r"\d+", text.split("-")[0]))
    return bool(re.fullmatch(r"v?\d+(?:\.\d+){1,3}", version)) and parts(version) > parts(than)


def _web(**more: Any):
    import httpx
    from .voice.ears import _certificates
    return httpx.Client(follow_redirects=True, timeout=httpx.Timeout(15), verify=_certificates(), headers={"User-Agent": f"Sky/{__version__}", "Accept-Encoding": "identity"}, **more)


def look() -> News | None:
    """The newest version, if it is newer than this one. Raises UpdateError when nobody knows."""
    import httpx
    project = origin()
    if not project:
        return None
    try:
        with _web() as web:
            reply = web.get(f"{API}/repos/{project}/releases/latest", headers={"Accept": "application/vnd.github+json"})
        if reply.status_code == 404:
            return None                     # nothing has been released yet
        reply.raise_for_status()
        facts = reply.json()
        version = str(facts["tag_name"]).removeprefix("v")
        wanted = f"Sky-{version}-windows.zip"
        file = next((each for each in facts.get("assets") or [] if each.get("name") == wanted), {})
        digest = str(file.get("digest") or "")
    except httpx.HTTPError as problem:
        log.info("no answer from GitHub: %s", type(problem).__name__)
        raise UpdateError(OFFLINE) from problem
    except (ValueError, KeyError, TypeError, AttributeError) as problem:
        raise UpdateError("GitHub gave me an answer I don't understand. Try again later.") from problem
    if not newer(version):
        return None
    return News(version, f"{SITE}/{project}/releases/tag/v{version}", str(file.get("browser_download_url") or ""),
                digest.removeprefix("sha256:") if re.fullmatch(r"sha256:[0-9a-f]{64}", digest) else "", int(file.get("size") or 0))


def folder() -> Path | None:
    """The folder with Sky.exe in it, or None when running from source."""
    from .shortcuts import program
    exe = program()
    return exe.parent if exe else None


def fetch(news: News, on_progress: Callable[[float], None], unwanted: threading.Event) -> Path | None:
    """Download it and make sure that it is what GitHub says. None when nobody wants it any more."""
    import httpx
    if not news.url or not news.sha256 or not 0 < news.size < MOST:
        raise UpdateError("GitHub doesn't say what the download has to look like, so I can't check it. Get it from the page of the release.")
    path = config.HOME / f"Sky-{news.version}-windows.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    digest, have = hashlib.sha256(), 0
    try:
        with _web() as web, web.stream("GET", news.url) as reply, path.open("wb") as file:
            reply.raise_for_status()
            for chunk in reply.iter_raw(1 << 17):
                have += len(chunk)
                if have > news.size:
                    break
                file.write(chunk)
                digest.update(chunk)
                on_progress(have / news.size)
                if unwanted.is_set():
                    break
    except httpx.HTTPError as problem:
        path.unlink(missing_ok=True)
        raise UpdateError("The download broke off. Try again.") from problem
    except OSError as problem:
        path.unlink(missing_ok=True)
        raise UpdateError("I couldn't save the download. Is this drive full?") from problem
    if unwanted.is_set():
        path.unlink(missing_ok=True)
        return None
    if digest.hexdigest() != news.sha256:
        path.unlink(missing_ok=True)
        raise UpdateError("The download isn't what it should be, so I threw it away. Try again later.")
    return path


def unpack(archive: Path, here: Path) -> Path:
    """The new version, in a folder inside the old one's."""
    new = here / WORK / "new"
    try:
        _remove(here / WORK)
        with zipfile.ZipFile(archive) as file:
            if any(not re.fullmatch(r"Sky/(?:[^/\\:]+/)*[^/\\:]*", name) or ".." in name.split("/") for name in file.namelist()):
                raise UpdateError("There is something in that download that doesn't belong there. I left everything as it was.")
            new.mkdir(parents=True)
            for info in file.infolist():
                target = new / info.filename.removeprefix("Sky/")
                if info.is_dir():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with file.open(info) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out, 1 << 20)
        if not (new / "Sky.exe").is_file():
            raise UpdateError("There is no Sky in that download. I left everything as it was.")
    except (OSError, zipfile.BadZipFile) as problem:
        _quietly(lambda: _remove(here / WORK))
        raise UpdateError(f"I can't write in {here}, or this drive is full. Unzip the new version yourself, over the old one.") from problem
    except UpdateError:
        _quietly(lambda: _remove(here / WORK))
        raise
    finally:
        archive.unlink(missing_ok=True)
    return new


def hand_over(here: Path, patience: float = 60) -> None:
    """Start the new version. Comes back when it is ready to take our place, and then we have to leave. Otherwise we stay."""
    new, ready = here / WORK / "new", here / WORK / "ready"
    try:
        ready.unlink(missing_ok=True)
        program = subprocess.Popen([str(new / "Sky.exe"), TAKE_OVER, str(here), str(os.getpid())], cwd=str(new), env=_clean() | {"SKY_HOME": str(config.HOME)}, creationflags=_ALONE,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.monotonic() + patience
        while time.monotonic() < end:
            if ready.exists():
                log.info("the new version is ready")
                return
            if program.poll() is not None:
                break
            time.sleep(.1)
        else:
            program.kill()
            program.wait(5)
    except (OSError, subprocess.TimeoutExpired) as problem:
        log.warning("the new version won't start: %s", type(problem).__name__)
    clean_up(here)
    raise UpdateError("The new version won't start on this PC, so I stay as I am.")


def take_over(here: Path, pid: int, patience: float = 120) -> bool:
    """Runs in the new version, out of its waiting room."""
    new, soon, old = here / WORK / "new", here / WORK / "soon", here / WORK / "old"
    (here / WORK / "ready").touch()
    moved, placed, fine = [], [], False
    try:
        if not _ended(pid, patience):
            raise OSError("the old version is still there")
        soon.mkdir(), old.mkdir()
        for name in (names := [entry.name for entry in new.iterdir() if entry.name != "data"]):
            _insist(lambda name=name: _put(new / name, soon / name))        # whatever takes long or fills the drive comes first, when nothing has changed yet
        for name in names:
            if (here / name).exists():
                _insist(lambda name=name: os.rename(here / name, old / name))
                moved.append(name)
            _insist(lambda name=name: os.rename(soon / name, here / name))
            placed.append(name)
        fine = True
        log.info("Sky %s is in its place", __version__)
    except OSError as problem:
        log.error("the update didn't work, so the old version comes back: %s", type(problem).__name__)
        for name in placed:
            _quietly(lambda name=name: _insist(lambda: _remove(here / name)))
        for name in moved:
            _quietly(lambda name=name: _insist(lambda: os.rename(old / name, here / name)))
    subprocess.Popen([str(here / "Sky.exe"), *([] if fine else [FAILED])], cwd=str(here), env=_clean(), creationflags=_ALONE,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return fine


def clean_up(here: Path | None) -> None:
    """What an update has left behind. Whoever took our place may still be on the way out, so not on the Qt thread."""
    if here and (here / WORK).is_dir():
        _quietly(lambda: _insist(lambda: _remove(here / WORK)))


def _clean() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if not name.startswith("SKY_")}


def _put(what: Path, where: Path) -> None:
    """Move it there. What we run from ourselves has to stay where it is until we are done, so that gets copied."""
    if what.is_dir():
        if what.name not in ("runtime", "app"):
            try:
                return os.rename(what, where)
            except OSError:
                pass
        where.mkdir(exist_ok=True)
        for entry in what.iterdir():
            _put(entry, where / entry.name)
    else:
        shutil.copyfile(what, where)


def _remove(what: Path) -> None:
    if what.is_dir() and not what.is_symlink():
        for entry in list(what.iterdir()):
            _remove(entry)
        what.rmdir()
    elif what.exists() or what.is_symlink():
        os.chmod(what, 0o666)           # Windows doesn't delete what is read-only
        what.unlink()


def _insist(on: Callable[[], None], seconds: float = PATIENCE) -> None:
    """A virus scanner or a cloud drive often has a file open for a moment, and then nobody else gets to move it."""
    end = time.monotonic() + seconds
    while True:
        try:
            return on()
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(.25)


def _quietly(do: Callable[[], None]) -> None:
    try:
        do()
    except OSError as problem:
        log.warning("something of the update stays behind: %s", type(problem).__name__)


def _ended(pid: int, patience: float) -> bool:
    """Wait for that program to end."""
    if sys.platform == "win32":
        import ctypes
        k = ctypes.WinDLL("kernel32")
        k.OpenProcess.restype, k.OpenProcess.argtypes = ctypes.c_void_p, [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k.WaitForSingleObject.argtypes, k.CloseHandle.argtypes = [ctypes.c_void_p, ctypes.c_uint32], [ctypes.c_void_p]
        handle = k.OpenProcess(0x00100000, 0, pid)          # SYNCHRONIZE
        if not handle:
            return True
        over = k.WaitForSingleObject(handle, int(patience * 1000)) == 0
        k.CloseHandle(handle)
        return over
    end = time.monotonic() + patience
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(.05)
    return False


def possible() -> bool:
    """Whether this copy can look for updates at all."""
    return sys.platform == "win32" and bool(origin()) and folder() is not None
