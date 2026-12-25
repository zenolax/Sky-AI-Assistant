"""What works without the interface, on a real Windows or Wine: files, windows, the clipboard, dark mode, links, games.

    python -m pytest tests/win/hands_direct.py
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time
import winreg

import pytest

from hands_common import TestWindow, desktop, until          # noqa: I001  (it prepares COM, so it has to come first)
from sky.brain.actions import Arrange, File, OpenUrl, Set
from sky.contracts import DesktopError
from sky.hands import apps, direct, windows
from sky.hands.files import known_folder
from sky.hands.win32 import user32

ON_WINE = hasattr(ctypes.WinDLL("ntdll"), "wine_get_version")
if ON_WINE:                             # it has no CopyFile2, and crashes instead of saying so
    shutil.copy2 = shutil.copy = lambda a, b: shutil.copyfile(a, b)


@pytest.fixture(scope="module")
def pc():
    return desktop()


@pytest.fixture(scope="module")
def window():
    made = TestWindow()
    yield made
    made.close()


@pytest.fixture
def scratch():
    folder = os.path.join(known_folder("documents"), f"sky test {os.getpid()} é")
    yield folder.replace("\\", "/"), f"documents/{os.path.basename(folder)}"
    subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def do(pc, action):
    pc.facts(action)
    return pc.direct(action)


def test_every_folder_people_know():
    for name in ("desktop", "documents", "downloads", "pictures", "music", "videos", "home"):
        assert os.path.isabs(known_folder(name)), name


def test_files_from_start_to_finish(pc, scratch):
    real, said = scratch
    assert do(pc, File("write", f"{said}/todo.txt", "milk\neggs é 🥚"))[0].startswith("written to ")
    assert open(f"{real}/todo.txt", "rb").read() == "milk\r\neggs é 🥚".encode()
    do(pc, File("append", f"{said}/todo.txt", "bread"))
    assert do(pc, File("read", f"{said}/todo.txt"))[1].endswith("milk\neggs é 🥚\nbread")
    facts = pc.facts(File("write", f"{said}/todo.txt", "x"))
    assert facts.exists and facts.paths[0].casefold() == f"{real}/todo.txt".casefold() and any(facts.paths[0].casefold().startswith(own.casefold()) for own in facts.own)
    do(pc, File("copy", f"{said}/todo.txt", f"{said}/sub"))
    do(pc, File("move", f"{said}/sub/todo.txt", f"{said}/sub/TODO.md"))
    assert os.listdir(f"{real}/sub") == ["TODO.md"]
    assert "todo.txt" in do(pc, File("find", "todo", said))[1]
    assert do(pc, File("trash", f"{said}/todo.txt"))[0] == "todo.txt is in the Recycle Bin" and not os.path.exists(f"{real}/todo.txt")
    with pytest.raises(DesktopError, match="There is no"):
        do(pc, File("trash", f"{said}/todo.txt"))


def test_what_gets_replaced_is_not_lost(pc, scratch):
    real, said = scratch
    do(pc, File("write", f"{said}/a.txt", "old"))
    assert "Recycle Bin" in do(pc, File("write", f"{said}/a.txt", "new"))[0] and open(f"{real}/a.txt").read() == "new"


@pytest.mark.skipif(ON_WINE, reason="Wine puts up a message, whatever it is told")
def test_a_file_in_use_stays(pc, scratch):
    real, said = scratch
    do(pc, File("write", f"{said}/busy.txt", "x"))
    handle = ctypes.WinDLL("kernel32").CreateFileW(f"{real}/busy.txt", 0x80000000, 0, None, 3, 0, None)      # nobody else may touch it
    try:
        with pytest.raises(DesktopError):
            do(pc, File("trash", f"{said}/busy.txt"))
        assert os.path.exists(f"{real}/busy.txt")
    finally:
        ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))


def test_the_clipboard(pc):
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user.GetClipboardData.restype = kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalLock.argtypes = [ctypes.c_void_p]

    def now():
        assert until(lambda: user.OpenClipboard(None))
        try:
            there = user.GetClipboardData(13)
            return ctypes.wstring_at(kernel.GlobalLock(there)) if there else ""
        finally:
            user.CloseClipboard()
    before = now()
    if not before and user.CountClipboardFormats():
        pytest.skip("somebody has a picture or files on the clipboard")
    text = 'two lines\nand an egg 🥚 "quoted"'
    pc.direct(Set("clipboard", text))
    try:
        assert now() == text.replace("\n", "\r\n")
    finally:
        before and pc.direct(Set("clipboard", before.replace("\r\n", "\n")))


def test_dark_and_light(pc):
    path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

    def light():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0]
    try:
        before = light()
    except OSError:
        before = 1
    assert pc.direct(Set("dark", "on"))[0] == "dark mode is on" and light() == 0
    assert pc.direct(Set("dark", "off"))[0] == "light mode is on" and light() == 1
    pc.direct(Set("dark", "off" if before else "on"))


def test_windows_go_where_they_should(pc, window):
    [area, *_] = windows.work_areas()
    window.front()

    def now():
        return windows.rect_of(window.handle)
    pc.direct(Arrange("left", "Hands test"))
    assert until(lambda: abs(now().left - area.left) <= 8 and abs(now().right - area.center[0]) <= 8 and now().height > area.height - 40), now()
    pc.direct(Arrange("right"))
    assert until(lambda: abs(now().left - area.center[0]) <= 8 and abs(now().right - area.right) <= 8), now()
    pc.direct(Arrange("max", "Hands test"))
    assert until(lambda: user32.IsZoomed(window.handle))
    pc.direct(Arrange("top", "Hands test"))
    assert until(lambda: not user32.IsZoomed(window.handle) and now().width > area.width - 20), now()
    pc.direct(Arrange("min", "Hands test"))
    assert until(lambda: user32.IsIconic(window.handle))
    pc.direct(Arrange("restore", "Hands test"))
    assert until(lambda: not user32.IsIconic(window.handle))
    if len(windows.work_areas()) < 2:
        with pytest.raises(DesktopError, match="only one monitor"):
            pc.direct(Arrange("other", "Hands test"))
    with pytest.raises(DesktopError, match="No open window matches"):
        pc.direct(Arrange("left", "No such thing"))


def test_closing_politely(pc):
    other = TestWindow()
    assert "is closed" in pc.direct(Arrange("close", "Hands test window"))[0]
    assert until(lambda: other.process.poll() is not None)


OURS = winreg.HKEY_LOCAL_MACHINE if ON_WINE else winreg.HKEY_CURRENT_USER       # Wine doesn't look at the user's own ones


def register(name, value, command="", link=False):
    with winreg.CreateKey(OURS, rf"Software\Classes\{name}") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)
        link and winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
    if command:
        with winreg.CreateKey(OURS, rf"Software\Classes\{name}\shell\open\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)


def forget(*names):
    for name in names:
        for part in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
            try:
                winreg.DeleteKey(OURS, rf"Software\Classes\{name}{part}")
            except OSError:
                pass


def test_opening_a_file_brings_its_window(pc, scratch):
    real, said = scratch
    os.makedirs(real, exist_ok=True)
    with open(f"{real}/viewer.py", "w", encoding="utf-8") as file:
        file.write("import ctypes, os, sys, time\ntime.sleep(1)\nctypes.windll.user32.MessageBoxW(0, 'hi', os.path.basename(sys.argv[1]), 0)\n")
    python = sys.executable.lower().replace("python.exe", "pythonw.exe")       # the other one opens a console first
    register("skytest.file", "Sky test", f'"{python}" "{real}/viewer.py" "%1"')
    register(".skytest", "skytest.file")
    try:
        open(f"{real}/zebra crossing.skytest", "w").close()
        assert do(pc, File("open", f"{said}/zebra crossing.skytest"))[0] == "opened"
        assert windows.front_window().title == "zebra crossing.skytest", "it waits until the window is there, and in front"
        pc.direct(Arrange("close", "zebra"))
        with pytest.raises(DesktopError, match="There is no"):
            do(pc, File("open", f"{said}/nothing.skytest"))
    finally:
        forget("skytest.file", ".skytest")


def test_links_into_programs(pc, scratch):
    """The program gets the link as one argument, whatever is in it."""
    real, said = scratch
    os.makedirs(real, exist_ok=True)
    script, note = f"{real}/handler.py", f"{real}/got.txt"
    with open(script, "w", encoding="utf-8") as file:
        file.write(f"import sys\nopen({note!r}, 'w', encoding='utf-8').write(repr(sys.argv[1:]))\n")
    register("skytest", "URL:Sky test", f'"{sys.executable}" "{script}" "%1"', link=True)
    try:
        assert isinstance(pc.facts(OpenUrl("skytest:x")).opens_with, str)
        pc._apps.open_url('skytest:search:a b" --evil "é')
        assert until(lambda: os.path.exists(note) and open(note).read(), 15) == "['skytest:search:a%20b%22%20--evil%20%22%C3%A9']"
        with pytest.raises(DesktopError, match="Nothing on this PC opens nosuchthing: links"):
            pc.facts(OpenUrl("nosuchthing:x"))
        assert pc.facts(OpenUrl("https://example.com")).opens_with == ""
    finally:
        forget("skytest")


@pytest.mark.skipif(not ON_WINE, reason="it would change where a real Steam thinks it lives")
def test_installed_games(scratch, monkeypatch):
    real, _ = scratch
    second = f"{real}/Library"
    for folder in (f"{real}/Steam/steamapps", f"{second}/steamapps", f"{real}/Epic/EpicGamesLauncher/Data/Manifests"):
        os.makedirs(folder)

    def put(path, text):
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)
    put(f"{real}/Steam/steamapps/libraryfolders.vdf", '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}' % second.replace("/", "\\\\"))
    game = '"AppState"\n{\n\t"appid"\t\t"%d"\n\t"name"\t\t"%s"\n\t"StateFlags"\t\t"%d"\n}'
    put(f"{real}/Steam/steamapps/appmanifest_730.acf", game % (730, "Counter-Strike 2", 4))
    put(f"{real}/Steam/steamapps/appmanifest_1.acf", game % (228980, "Steamworks Common Redistributables", 4))
    put(f"{second}/steamapps/appmanifest_2.acf", game % (620, "Portal 2", 4))
    put(f"{second}/steamapps/appmanifest_3.acf", game % (400, "Half There", 1026))
    put(f"{real}/Epic/EpicGamesLauncher/Data/Manifests/x.item", '{"DisplayName": "Fortnite", "AppName": "Fortnite", "CatalogNamespace": "fn", "CatalogItemId": "abc123", "bIsApplication": true}')
    monkeypatch.setenv("ProgramData", real)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
        winreg.SetValueEx(key, "SteamPath", 0, winreg.REG_SZ, f"{real}/Steam")
    try:
        found = {app.name: app.launch for app in apps._games()}
        assert found == {"Counter-Strike 2": "steam://rungameid/730", "Portal 2": "steam://rungameid/620",
                         "Fortnite": "com.epicgames.launcher://apps/fn%3Aabc123%3AFortnite?action=launch&silent=true"}
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")


def test_the_volume(pc):
    """Up, down and mute, and back to where it was. Without speakers it says so."""
    try:
        before = pc.direct(Set("volume", "+0"))[0]
    except DesktopError as problem:
        assert "no speakers" in str(problem) or ON_WINE
        pytest.skip(f"no sound here: {problem}")
    level = int(before.split()[-2].rstrip("%"))
    try:
        assert pc.direct(Set("volume", "30"))[0] == "the volume is 30% now"
        assert pc.direct(Set("volume", "+10"))[0] == "the volume is 40% now"
        assert pc.direct(Set("volume", "mute"))[0] == "the volume is muted now"
        assert pc.direct(Set("volume", "unmute"))[0] == "the volume is 40% now"
        with pytest.raises(DesktopError, match="isn't playing anything"):
            pc.direct(Set("volume", "20", "Some Program That Isn't There"))
    finally:
        pc.direct(Set("volume", str(level)))


def test_whether_something_plays():
    assert direct.something_plays() in (True, False)        # and it doesn't fall over, whatever is plugged in


@pytest.mark.skipif(ON_WINE, reason="Wine has no PowerShell")
def test_a_command(pc):
    said, text = direct.run("Get-Volume C | Select-Object DriveLetter", pc._control)
    assert said == "done" and "DriveLetter" in text and "C" in text
    said, text = direct.run('"é 🥚"; Get-Item C:\\no\\such\\thing', pc._control)
    assert "é 🥚" in text and "Cannot find path" in text
    began = time.monotonic()
    direct.run("1", pc._control)
    print(f"a command takes {time.monotonic() - began:.2f} s")
