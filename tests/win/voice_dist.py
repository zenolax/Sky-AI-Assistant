"""Tries the finished dist/Sky folder the way the world will: from a horrible path, next to another Python, from the
wrong working directory, half unzipped. Needs only a Windows Python: python tests/win/voice_dist.py [folder]

The app inside is swapped for a stand-in that reports what it sees, so this tests the launcher and the bundled Python.
With PHONON set to a folder that holds the voice model, it has to talk, too."""
import ctypes
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

DIST = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parents[2] / "dist/Sky")

STAND_IN = r'''
import json, os, sys, time
started = time.perf_counter()
if "crash" in sys.argv: raise RuntimeError("on purpose")
if "seven" in sys.argv: sys.exit(7)
out = {"argv": sys.argv[1:], "exe": sys.executable, "path": sys.path, "home": os.environ["SKY_HOME"], "cwd": os.getcwd(),
       "utf8": sys.flags.utf8_mode, "isolated": sys.flags.isolated, "stdout": repr(sys.stdout), "json": json.__file__,
       "main": __spec__.name, "qt": os.environ.get("QT_PLUGIN_PATH")}
def attempt(name, work):
    import threading; t = time.perf_counter()
    def run():
        try: out[name] = str(work())
        except BaseException as e: out[name] = f"FAILED {type(e).__name__}: {e}"
    if name == "com": thread = threading.Thread(target=run); thread.start(); thread.join()     # never on Qt's thread
    else: run()
    out[name] += f" [{time.perf_counter() - t:.2f}s]"
def qt():
    from PySide6 import QtCore, QtGui, QtWidgets
    app = QtWidgets.QApplication([])
    label = QtWidgets.QLabel("hello"); label.resize(200, 60); label.show(); app.processEvents()
    formats = {bytes(f).decode() for f in QtGui.QImageReader.supportedImageFormats()}
    return app.platformName(), app.style().objectName(), sorted(formats & {"png", "jpg", "ico"}), label.grab().width()
def pictures():
    import io, mss, PIL.Image, PIL.ImageDraw, PIL.ImageFont
    with mss.MSS() if hasattr(mss, "MSS") else mss.mss() as s: shot = s.grab(s.monitors[0])
    image = PIL.Image.frombytes("RGB", shot.size, shot.rgb)
    PIL.ImageDraw.Draw(image).text((5, 5), "ok", font=PIL.ImageFont.load_default(30))
    file = io.BytesIO(); image.save(file, "JPEG"); return image.size, len(file.getvalue()) > 1000
def speech():
    import numpy, faster_whisper, onnxruntime
    from faster_whisper.vad import get_vad_model
    onnxruntime.disable_telemetry_events()
    return get_vad_model()(numpy.zeros(5120, "float32")).max() < 0.5, faster_whisper.__version__
def name():
    import numpy
    from sky.voice import wake
    from sky.voice.ears import FRAME, Ears
    ears = Ears(); ears._load_detector(); sounds = numpy.load(os.path.join(os.path.dirname(__file__), "sounds.npz")); heard = {}
    for which in ("sky", "hey_sky", "pizza"):
        attention = wake._Attention(ears._detector(), wake._Spotter())
        sound = numpy.concatenate([numpy.zeros(8000), sounds[which] / 32768, numpy.zeros(16000)]).astype("float32")
        heard[which] = "name" in [attention.feed(sound[at:at + FRAME]) for at in range(0, len(sound) - FRAME, FRAME)]
    assert heard == {"sky": True, "hey_sky": True, "pizza": False}, heard
    return heard
def talk():
    import numpy
    from sky.voice.natural import PEOPLE, Natural
    natural = Natural()
    assert natural.possible, "this processor should do"
    import ptts
    if not natural.installed(): return "it could, if the model were here"
    for person in PEOPLE: natural.load(person)
    sound = numpy.concatenate(list(natural._engine.stream("Hello, this is Sky. How do I sound?", voice="Maeve")))
    assert 1.5 < len(sound) / 24000 < 6 and .02 < sound.std() < .3, (len(sound), sound.std())
    return f"{len(sound) / 24000:.1f} s of sound"
def sound():
    import sounddevice; return [a["name"] for a in sounddevice.query_hostapis()]
def com():
    sys.coinit_flags = 0
    import comtypes.client
    os.makedirs("C:\\", exist_ok=True)
    comtypes.client.GetModule(("{00020430-0000-0000-C000-000000000046}", 2, 0))
    import comtypes.gen; return list(comtypes.gen.__path__), sorted(os.listdir(comtypes.gen.__path__[0]))[:2]
def web():
    import httpx, ssl, certifi; ssl.create_default_context(cafile=certifi.where()); return httpx.__version__
def dlls():
    import ctypes; from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32"); k.GetCurrentProcess.restype = w.HANDLE
    k.K32EnumProcessModules.argtypes = [w.HANDLE, ctypes.POINTER(w.HMODULE), w.DWORD, ctypes.POINTER(w.DWORD)]
    k.GetModuleFileNameW.argtypes = [w.HMODULE, w.LPWSTR, w.DWORD]
    mods, need, name = (w.HMODULE * 1024)(), w.DWORD(), ctypes.create_unicode_buffer(1024)
    k.K32EnumProcessModules(k.GetCurrentProcess(), mods, ctypes.sizeof(mods), ctypes.byref(need)); out["dlls"] = []
    for m in mods[:need.value // ctypes.sizeof(w.HMODULE)]:
        k.GetModuleFileNameW(m, name, 1024); out["dlls"].append(name.value)
    return len(out["dlls"])
if "full" in sys.argv:
    for name, work in (("qt", qt), ("pictures", pictures), ("speech", speech), ("name", name), ("talk", talk), ("sound", sound), ("com", com), ("web", web), ("dll_count", dlls)):
        attempt(name, work)
out["seconds"] = round(time.perf_counter() - started, 2)
with open(os.path.join(os.environ["SKY_HOME"], "report.json"), "w", encoding="utf-8") as f: json.dump(out, f)
'''

user32 = ctypes.WinDLL("user32", use_last_error=True)
failures = []


def check(what: str, ok: bool, detail: object = "") -> None:
    print(("ok    " if ok else "WRONG ") + what + (f": {detail}" if detail != "" and not ok else ""), flush=True)
    if not ok:
        failures.append(what)


def message_box(seconds: float = 20) -> str:
    """Wait for the launcher's message, return what it says and click it away."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(window, _):
        text = ctypes.create_unicode_buffer(2000)
        user32.GetClassNameW(window, text, 100)
        if text.value == "#32770" and user32.IsWindowVisible(window):
            user32.GetWindowTextW(window, text, 100)
            if text.value == "Sky":
                parts = []

                @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
                def child(part, _):
                    user32.SendMessageW(part, 0x0D, 2000, text)     # GetWindowText can't read other programs' labels
                    parts.append(text.value)
                    return True
                user32.EnumChildWindows(window, child, 0)
                found.append(max(parts, key=len, default=""))
                user32.PostMessageW(window, 0x10, 0, 0)
        return True
    until = time.monotonic() + seconds
    while not found and time.monotonic() < until:
        user32.EnumWindows(look, 0)
        time.sleep(0.1)
    return found[0] if found else ""


with tempfile.TemporaryDirectory() as temp:
    deep = Path(temp) / "Jeux vidéo & Ünïcödé — ja 日本 (copy)" / ("a folder somebody named very thoroughly " * 2).strip() / "Sky"
    shutil.copytree(DIST, deep, copy_function=shutil.copyfile)      # copy2 needs something Wine lacks
    shutil.move(deep / "app/sky", deep / "app/whole")
    (deep / "app/sky").mkdir()
    for part in ("voice", "config.py"):         # what hears our name is tried as it is
        shutil.move(deep / "app/whole" / part, deep / "app/sky" / part)
    shutil.rmtree(deep / "app/whole")
    shutil.copyfile(Path(__file__).parents[1] / "sounds.npz", deep / "app/sky/sounds.npz")
    (deep / "app/sky/__init__.py").write_text("")
    (deep / "app/sky/__main__.py").write_text(STAND_IN, "utf-8")
    if os.environ.get("PHONON"):
        shutil.copytree(os.environ["PHONON"], deep / "data/models/phonon-31m-en", copy_function=shutil.copyfile)
    exe = deep / "Sky.exe"
    print(f"{len(str(deep))} characters deep")

    data = exe.read_bytes()
    header = struct.unpack_from("<I", data, 60)[0]
    check("it's a window program, so no console ever", struct.unpack_from("<H", data, header + 24 + 68)[0] == 2)

    # A trap: another Python's settings, and files that must not be picked up from the current folder or PATH.
    trap = Path(temp) / "trap"
    trap.mkdir()
    for name in ("json.py", "sky.py", "sitecustomize.py", "os.py", "numpy.py"):
        (trap / name).write_text("raise SystemExit(99)")
    for name in ("python312.dll", "python3.dll", "vcruntime140.dll", "msvcp140.dll", "portaudio.dll", "Qt6Core.dll", "libffi-8.dll"):
        (trap / name).write_bytes(b"not a dll")
    hostile = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "SKY"))} | {
        "PYTHONHOME": str(trap), "PYTHONPATH": str(trap), "PYTHONSTARTUP": str(trap / "json.py"), "PYTHONMALLOC": "nonsense",
        "PYTHONUTF8": "banana", "PYTHONINSPECT": "1", "QT_PLUGIN_PATH": str(trap), "QT_QPA_PLATFORM": "nonsense",
        "QT_QPA_PLATFORM_PLUGIN_PATH": str(trap), "PATH": f"{trap};{os.environ['PATH']}"}

    t = time.perf_counter()
    done = subprocess.run([str(exe), "full", "two words", 'quo"te', "é日本"], cwd=trap, env=hostile, timeout=120)
    took = time.perf_counter() - t
    try:
        report = json.loads((deep / "data/report.json").read_text("utf-8"))
    except OSError:
        report = {}
    check("it runs, from there, with all that in the way", done.returncode == 0 and bool(report), done.returncode)
    print(json.dumps({k: v for k, v in report.items() if k not in ("dlls", "path")}, indent=1, ensure_ascii=False))
    print(f"{took:.1f} s in all")
    check("arguments arrive whole", report.get("argv") == ["full", "two words", 'quo"te', "é日本"], report.get("argv"))
    check("it runs as Sky.exe", report.get("exe", "").lower() == str(exe).lower(), report.get("exe"))
    check("code comes only from its own folder", all(p.lower().startswith(str(deep).lower()) for p in report.get("path", ["?"])),
          report.get("path"))
    check("data goes next to the program", report.get("home", "").lower() == str(deep / "data").lower(), report.get("home"))
    check("the trap folder isn't kept busy", report.get("cwd", "").lower() == str(deep).lower(), report.get("cwd"))
    check("isolated, UTF-8, run as a module", (report.get("isolated"), report.get("utf8"), report.get("main")) == (1, 1, "sky.__main__"))
    for name in ("qt", "pictures", "speech", "name", "talk", "sound", "com", "web"):
        check(f"{name} works", "FAILED" not in report.get(name, "FAILED"), report.get(name))
    system = os.environ["SystemRoot"].lower()
    strangers = [d for d in report.get("dlls", ["?"]) if not d.lower().startswith((str(deep).lower(), system))]
    check("every DLL is ours or Windows'", not strangers, strangers)
    print("runtime DLLs from:", sorted({d for d in report.get("dlls", []) if "140" in d.lower() and "api-ms" not in d.lower()}))
    before = {p for p in deep.rglob("*") if "data" not in p.relative_to(deep).parts}
    subprocess.run([str(exe), "again"], timeout=60)
    after = {p for p in deep.rglob("*") if "data" not in p.relative_to(deep).parts}
    check("running it leaves nothing behind outside data", after == before, sorted(after - before)[:5])

    check("exit codes come through", subprocess.run([str(exe), "seven"], timeout=60).returncode == 7)
    done = subprocess.run([str(exe), "crash", "--check"], timeout=60)
    crash = deep / "data/crash.txt"
    check("a crash is written down", done.returncode == 1 and crash.exists() and "on purpose" in crash.read_text("utf-8"), done.returncode)

    with subprocess.Popen([str(exe), "crash"]) as running:
        text = message_box()
        check("and shown in words", "fell over" in text and "on purpose" in text, text)
        check("then it stops", running.wait(20) == 1)

    elsewhere = Path(temp) / "home of my own"
    elsewhere.mkdir()
    subprocess.run([str(exe)], env=os.environ | {"SKY_HOME": str(elsewhere)}, timeout=60)
    check("SKY_HOME wins when set", (elsewhere / "report.json").exists())

    shutil.rmtree(deep / "data")
    (deep / "data").write_text("a file, so no folder can be made here")
    subprocess.run([str(exe)], env=os.environ | {"LOCALAPPDATA": str(trap)}, timeout=60)
    check("a read-only program folder moves the data to AppData", (trap / "Sky/report.json").exists())

    (deep / "runtime/python312.zip").rename(deep / "runtime/gone")
    with subprocess.Popen([str(exe)]) as running:
        text = message_box()
        check("a half-unzipped copy says so", "Extract All" in text, text)
        check("and stops", running.wait(20) == 1)

print("ALL GOOD" if not failures else f"{len(failures)} WRONG")
sys.exit(bool(failures))
