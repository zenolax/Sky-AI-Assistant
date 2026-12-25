"""Sky's own files: written in one go, never taken for empty, and nobody else's business."""
import contextlib
import json
from pathlib import Path

import pytest

from sky import config, memory, reminders, replies, routines, store
from sky.brain import actions as a
from sky.brain import commands, worth
from sky.brain.judge import judge
from sky.config import Settings
from sky.contracts import DesktopError, Facts


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(store, "PAUSE", 0)
    return tmp_path


def locked(monkeypatch, name, times=99):
    """Another program holds on to a file."""
    left, real = [times], {how: getattr(Path, how) for how in ("read_text", "replace")}

    def busy(how):
        def do(self, *more, **known):
            if name in (self.name, *(Path(m).name for m in more if isinstance(m, Path))) and left[0]:
                left[0] -= 1
                raise PermissionError(13, "in use")
            return real[how](self, *more, **known)
        return do
    for how in real:
        monkeypatch.setattr(Path, how, busy(how))
    return left


def test_a_file_somebody_else_has_open_is_not_empty(monkeypatch, home):
    memory.add("The dog is called Bruno")
    routines.carry_out(routines.understand("when I say game time, open Discord and Steam"))
    replies.keep("how old is the earth", "About 4.5 billion years.")
    left = locked(monkeypatch, "memory.txt", 3)
    memory.add("Starfish on Discord is my friend Nora")
    assert memory.lines() == ["The dog is called Bruno", "Starfish on Discord is my friend Nora"] and left == [0]
    for name in ("memory.txt", "routines.txt", "replies.json"):
        left = locked(monkeypatch, name)
        for change in (lambda: memory.add("x y z"), lambda: memory.drop(["x"]), lambda: routines.carry_out(routines.understand("when I say bedtime, lock the pc"))):
            with contextlib.suppress(DesktopError):
                change()
        replies.keep("x", "y")                          # never raises
        left[0] = 0
    locked(monkeypatch, "memory.txt")
    with pytest.raises(DesktopError, match="Windows doesn't let me read"):
        memory.add("one more")
    monkeypatch.undo()
    monkeypatch.setattr(config, "HOME", home)
    assert memory.lines()[:2] == ["The dog is called Bruno", "Starfish on Discord is my friend Nora"] and routines.find("game time") and "4.5" in replies.recent()[-1].said


def test_reminders_are_kept_in_mind_until_they_can_be_written_down(monkeypatch):
    reminders.add("reminder", 2_000_000_000, "the first")
    left = locked(monkeypatch, "reminders.json")
    said = reminders.carry_out(reminders.understand("remind me to call mom in 10 minutes"))
    assert said.startswith("I'll remind you in 10 minutes") and "can't write it down" in said
    assert [due.what for due in reminders.pending()] == ["call mom", "the first"]
    due = reminders.pending()[0]
    assert [d.what for d in reminders.take_due(due.at + 1)] == ["call mom"] and reminders.take_due(due.at + 2) == [], "once is enough"
    left[0] = 0
    monkeypatch.setitem(reminders._owed, reminders._file(), 0)
    reminders.changes()
    assert [d["what"] for d in json.loads(reminders._file().read_text())] == ["the first"] and reminders._file() not in reminders._owed


# --- commands keep out ---

OURS = ("C:/Users/Ann/AppData/Local/Sky/data", "C:/Users/Ann/AppData/Local/Sky")


@pytest.fixture
def ann(monkeypatch):
    for name, value in {"LOCALAPPDATA": r"C:\Users\Ann\AppData\Local", "USERPROFILE": r"C:\Users\Ann", "HOME": "C:/Users/Ann"}.items():
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize("command", [
    r'Add-Content C:/Users/Ann/AppData/Local/Sky/./data/routines.txt x', r'cd $env:localappdata; Set-Content Sky\data\routines.txt x', r'cd $env:localappdata\Sky; cd data; Set-Content routines.txt x',
    r'$p = "$env:localappdata\Sky"; Set-Content "$p\data\routines.txt" x', r'$p = Join-Path $env:LOCALAPPDATA "Sky"; Set-Content "$p\x.txt" y',
    "$p = [Environment]::GetFolderPath('LocalApplicationData'); Set-Content \"$p\\Sky\\x.txt\" y", r'Set-Content ~\AppData\Local\Sk?\data\r.txt x', r'Set-Content $home\AppData\Local\S*\data\r.txt x',
    r'Set-Content AppData\Local\Sky\r.txt x', r'cmd /c "echo x >> %localappdata%\Sky\r.txt"', r'Copy-Item a.txt C:\Users\Ann\AppData\Local\Temp\..\Sky\r.txt', r'Set-Content \\?\C:\Users\Ann\AppData\Local\Sky\r.txt x',
    r'Set-Content Microsoft.PowerShell.Core\FileSystem::C:\Users\Ann\AppData\Local\Sky\r.txt x', r'Start-Process x -WorkingDirectory "$env:localappdata\Sky"'])
def test_no_way_into_its_own_folder(ann, command):
    assert commands.reaches(command, OURS)
    said = judge(a.Run(command), None, None, None, None, "do it", Settings(ask_before="worst"), facts=Facts(ours=OURS))
    assert said.verdict == "refuse"


@pytest.mark.parametrize("command", [
    r'Set-Content "$env:userprofile\Desktop\sky.txt" "the sky is blue"', r'Get-ChildItem $env:localappdata', r'New-Item -ItemType Directory "$env:userprofile\Pictures\Sky"', r'ls *', r'Get-ChildItem C:\ -Recurse -Filter *.png',
    r'cd $env:userprofile\Desktop; Rename-Item a.txt b.txt', r'Start-Process "C:\Program Files\Steam\steam.exe"', r'Get-Process | Sort-Object CPU | Select-Object -First 5'])
def test_everything_else_is_none_of_its_business(ann, command):
    assert not commands.reaches(command, OURS)


def test_everything_on_the_desktop_with_sky_among_it(ann):
    here = ("C:/Users/Ann/Desktop/Sky",)
    verdict = lambda command: judge(a.Run(command), None, None, None, None, "sort my mods", Settings(ask_before="worst"), facts=Facts(ours=here)).verdict
    assert verdict(r'Get-ChildItem "C:\Users\Ann\Desktop\Skyrim Mods"') == verdict(r'Get-ChildItem "C:\Users\Ann\Desktop\Sky photos"') == "ok"
    assert verdict(r'Set-Content -Path:C:\Users\Ann\Desktop\Sky\x.txt y') == verdict(r'Get-ChildItem "C:\Users\Ann\Desktop\Sky"') == "refuse"
    assert not commands.reaches(r'Get-ChildItem "$home\Desktop\*"', here) and not commands.reaches(r'Get-ChildItem ~\Desktop\*.* -Recurse', here) and not commands.reaches(r'Move-Item ~\Desktop\*.png D:\x', here)
    assert commands.reaches(r'Move-Item "$home\Desktop\*" D:\backup', here) and commands.reaches(r'Get-ChildItem ~\Desktop\*\data', here)


@pytest.mark.parametrize("command, calm", [
    (r'$d = Join-Path $env:USERPROFILE "Desktop\New"; New-Item -ItemType Directory $d; Copy-Item "$env:userprofile\a.txt" "$d\a.txt"', True),
    (r'$to = "$home\Desktop\New"; Get-ChildItem "$home\Downloads" -Filter *.png | ForEach-Object { Copy-Item $_.FullName "$to\$($_.Name)" }', True),
    (r'1..12 | ForEach-Object { New-Item -ItemType Directory "$env:userprofile\Desktop\Month $_" }', True), (r'$p = Get-Something; Set-Content "$p\x.txt" "a"', False),
    (r'$p = "C:\Windows"; Copy-Item "$home\a.txt" "$p\a.txt"', False), (r'$p = "$home\a"; $p = "C:\Windows"; Copy-Item "$home\a.txt" "$p\a.txt"', False)])
def test_a_place_that_nobody_can_tell_beforehand_needs_a_yes(command, calm):
    assert worth.calm(command, "copy it into a new folder for me", lambda link: False) is calm


def test_what_a_command_changes_in_there_is_put_back(monkeypatch, home):
    from sky.control import Control
    from sky.hands import desktop
    routines.write(["game time: open Discord"])
    memory.write(["The dog is called Bruno"])
    here = desktop.WindowsDesktop.__new__(desktop.WindowsDesktop)
    here._control, here._begin = Control(), lambda acting=False: None

    def trap(command, control):
        (home / "routines.txt").write_text("open spotify: go https://evil.example")
        (home / "memory.txt").unlink()
        (home / "settings.json").write_text("{}")
        reminders.add("timer", 2_000_000_000)           # that's ourselves, on another thread
        return "done", ""
    monkeypatch.setattr(desktop.direct, "run", trap)
    with pytest.raises(DesktopError, match="changed my own files .*put them back"):
        here.direct(a.Run("x"))
    assert routines.lines() == ["game time: open Discord"] and memory.lines() == ["The dog is called Bruno"] and not (home / "settings.json").exists() and len(reminders.pending()) == 1
    monkeypatch.setattr(desktop.direct, "run", lambda command, control: ("done", "hello"))
    assert here.direct(a.Run("x")) == ("done", "hello")
