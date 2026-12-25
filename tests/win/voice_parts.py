"""Shortcuts, start with Windows, the voice and stopping Claude Code's sign-in, on a real Windows or Wine.
    python tests/win/voice_parts.py
Puts things back afterwards. Says one sentence if there's a voice."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import winreg
from pathlib import Path

from sky import claude_setup, shortcuts
from sky.voice.mouth import Mouth

failures = []


def check(what: str, ok: bool, detail: object = "") -> None:
    print(("ok    " if ok else "WRONG ") + what + (f": {detail}" if not ok else ""), flush=True)
    if not ok:
        failures.append(what)


with tempfile.TemporaryDirectory() as temp:
    exe = Path(temp) / "Ünïcödé 日本 & co" / "Sky.exe"
    exe.parent.mkdir()
    exe.write_bytes(Path(sys.executable).read_bytes())
    real, shortcuts.program = shortcuts.program, lambda: exe
    desktop, menu = (shortcuts._folder(place) / "Sky.lnk" for place in (shortcuts.DESKTOP, shortcuts.START_MENU))
    try:
        check("adds both icons", shortcuts.add(desktop=True, start_menu=True) and desktop.exists() and menu.exists(), (desktop, menu))
        data = desktop.read_bytes()
        check("they point at the program, accents and all", str(exe).encode("utf-16-le") in data, len(data))
        check("adding again is fine", shortcuts.add(True, False))
        shortcuts.remove(), shortcuts.remove()
        check("and takes them away", not desktop.exists() and not menu.exists())

        check("doesn't start with Windows yet", shortcuts.runs_at_login() is False)
        shortcuts.run_at_login(True)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, shortcuts.RUN) as key:
            value = winreg.QueryValueEx(key, "Sky")[0]
        check("starts with Windows, path in quotes", value == f'"{exe}"' and shortcuts.runs_at_login(), value)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, shortcuts.SWITCHED_OFF) as key:
            winreg.SetValueEx(key, "Sky", 0, winreg.REG_BINARY, bytes([3] + [0] * 11))
        check("notices it was switched off in Task Manager", shortcuts.runs_at_login() is False)
        shortcuts.run_at_login(True)
        check("and can switch it back on", shortcuts.runs_at_login())
        shortcuts.program = lambda: exe.parent / "moved" / "Sky.exe"
        check("a moved folder doesn't count", shortcuts.runs_at_login() is False)
        shortcuts.run_at_login(False), shortcuts.run_at_login(False)
        shortcuts.program = lambda: exe
        check("and off again", shortcuts.runs_at_login() is False)
        shortcuts.program = real
        check("from source it does nothing", shortcuts.add(True, True) is False and not desktop.exists())
    finally:
        shortcuts.program = lambda: exe
        shortcuts.run_at_login(False), shortcuts.remove()

    # A Claude Code installed by npm hides behind a .cmd. Cancelling has to stop the real one, not just the script.
    folder = Path(temp) / "npm"
    folder.mkdir()
    (folder / "claude.py").write_text("import os, sys, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\n"
                                      "print('visit:\\nhttps://claude.ai/oauth?x=1\\nPaste code here > ', end='', flush=True)\ntime.sleep(60)")
    note = folder / "pid"
    (folder / "claude.cmd").write_text(f'@"{sys.executable}" "{folder / "claude.py"}" "{note}"\n')
    children = claude_setup._children

    def include_python(parent):         # the stand-in for claude.exe is called python.exe
        entry, found = claude_setup._Entry(size=claude_setup.ctypes.sizeof(claude_setup._Entry)), []
        kernel32 = claude_setup.ctypes.WinDLL("kernel32")
        kernel32.CreateToolhelp32Snapshot.restype = claude_setup.ctypes.c_void_p
        snapshot = claude_setup.ctypes.c_void_p(kernel32.CreateToolhelp32Snapshot(2, 0))
        more = kernel32.Process32FirstW(snapshot, claude_setup.ctypes.byref(entry))
        while more:
            if entry.parent == parent and entry.name.lower() == "python.exe":
                found.append(entry.id)
            more = kernel32.Process32NextW(snapshot, claude_setup.ctypes.byref(entry))
        return found
    claude_setup._children = include_python
    cancel, lines = threading.Event(), []
    threading.Timer(3, cancel.set).start()
    started = time.monotonic()
    signed = claude_setup.sign_in(str(folder / "claude.cmd"), lines.append, cancel)
    check("a cancelled sign-in stops", signed is False and time.monotonic() - started < 6, time.monotonic() - started)
    time.sleep(0.5)
    pid = int(note.read_text()) if note.exists() else 0
    kernel32 = claude_setup.ctypes.WinDLL("kernel32")
    handle = kernel32.OpenProcess(0x1000, False, pid)
    code = claude_setup.ctypes.c_uint32()
    alive = bool(handle) and kernel32.GetExitCodeProcess(handle, claude_setup.ctypes.byref(code)) and code.value == 259
    check("and so does the program behind the script", bool(pid) and not alive, pid)
    check("listing processes works", isinstance(children(os.getpid()), list))

mouth = Mouth()
started = time.monotonic()
voices = mouth.voices()
print(f"voices ({time.monotonic() - started:.1f} s):", voices)
mouth.say("Hello. If you can hear this, I can talk.")
time.sleep(1 if not voices else 0.4)
print("speaking:", mouth.speaking)
until = time.monotonic() + 8
while mouth.speaking and time.monotonic() < until:
    time.sleep(0.1)
check("it stops talking by itself", not mouth.speaking)
mouth.close()
print("ALL GOOD" if not failures else f"{len(failures)} WRONG")
sys.stdout.flush()
os._exit(bool(failures))
