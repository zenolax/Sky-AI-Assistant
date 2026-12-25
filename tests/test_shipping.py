"""Setting up Claude Code, shortcuts, the check-up and the parts of the build that can be tried without building everything."""
import io
import json
import re
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
import types
import zipfile
from pathlib import Path

import pytest

from sky import claude_setup, doctor, shortcuts
from sky.claude_setup import SetupError
from sky.config import Settings
from sky.contracts import BrainError, Rect, Screen, Window

ROOT = Path(__file__).parents[1]
posix = pytest.mark.skipif(sys.platform == "win32", reason="the pretend programs are scripts")


@pytest.fixture
def program(tmp_path):
    """Writes a pretend program and returns its path."""
    def make(name: str, code: str) -> str:
        path = tmp_path / name
        path.write_text(f"#!{sys.executable}\nimport sys, time, json, os\nhere = {str(tmp_path)!r}\n"
                        "say = lambda *a, **k: print(*a, **{'flush': True} | k)\n" + code)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)
    return make


# --- installing Claude Code ---

def install_with(monkeypatch, winget: str | None, cancel=None):
    monkeypatch.setattr(claude_setup.shutil, "which", lambda name, path=None: winget)
    lines = []
    claude_setup.install(lines.append, cancel or threading.Event())
    return lines


@posix
def test_install(monkeypatch, program, tmp_path):
    winget = program("winget", '''
open(here + "/args", "w").write(json.dumps(sys.argv[1:]))
say("\\r   - \\r   \\\\ \\r", end="")
say("Gefunden Claude Code [Anthropic.ClaudeCode] Version 2.1.354\\nMicrosoft ist nicht verantwortlich...")
for n in ("1.00 MB", "60.0 MB", "60.0 MB", "120 MB"): say(f"\\r  \\u2588\\u2588\\u2592\\u2592  {n} / 120 MB", end=""); time.sleep(.1)
say("\\nErfolgreich installiert")''')
    assert install_with(monkeypatch, winget) == [
        "Asking Windows to install Claude Code", "Downloading Claude Code, 1.00 MB of 120 MB", "Downloading Claude Code, 60.0 MB of 120 MB",
        "Installing Claude Code", "Claude Code is installed"]
    assert json.loads((tmp_path / "args").read_text()) == [
        "install", "--id", "Anthropic.ClaudeCode", "-e", "--source", "winget", "--silent", "--accept-package-agreements",
        "--accept-source-agreements"]


@pytest.mark.parametrize("code, words", [
    (0x8A15002B, None), (0x8A150061, None), (0x80072EE7, "reach the internet"), (0x8A150008, "reach the internet"),
    (0x8A15010F, "rules on this PC"), (0x8A150102, "Let it finish"), (0x80070070, "drive is full"), (0x8A150014, "install it yourself"),
    (0x8A150011, "nothing was installed"), (0x8A15010C, "stopped before"), (0x80004005, "error 0x80004005.*install Claude Code yourself")])
def test_install_outcomes(monkeypatch, code, words):
    monkeypatch.setattr(claude_setup, "_run", lambda *a, **k: code)
    if words is None:
        assert install_with(monkeypatch, "winget")[-1] == "Claude Code was already installed"
    else:
        with pytest.raises(SetupError, match=words):
            install_with(monkeypatch, "winget")


def test_no_winget(monkeypatch):
    with pytest.raises(SetupError, match="App Installer.*code.claude.com"):
        install_with(monkeypatch, None)


@posix
def test_cancelling_the_install_stops_winget(monkeypatch, program, tmp_path):
    winget = program("winget", 'open(here + "/pid", "w").write(str(os.getpid())); time.sleep(60)')
    cancel = threading.Event()
    threading.Timer(0.6, cancel.set).start()
    started = time.monotonic()
    install_with(monkeypatch, winget, cancel)
    assert time.monotonic() - started < 2 and not Path(f"/proc/{(tmp_path / 'pid').read_text()}").exists()


# --- signing in ---

CLAUDE = '''
if sys.argv[1:] == ["auth", "status", "--json"]:
    ok = os.path.exists(here + "/signed-in")
    say(json.dumps({"loggedIn": ok, "email": "someone@example.com", "authMethod": "claude.ai"})); sys.exit(0 if ok else 1)
assert sys.argv[1:] == ["auth", "login"], sys.argv
'''


@posix
def test_signing_in_happens_in_claude_code(program, caplog):
    caplog.set_level("DEBUG")
    claude = program("claude", CLAUDE + 'time.sleep(.5); open(here + "/signed-in", "w")')
    assert not claude_setup.signed_in(claude)
    assert claude_setup.open_claude_code(claude, threading.Event()) is True
    assert claude_setup.signed_in(claude) and "someone" not in caplog.text


@posix
def test_signing_in_can_fail_or_be_cancelled(program, tmp_path):
    assert claude_setup.open_claude_code(program("claude", CLAUDE + "sys.exit(1)"), threading.Event()) is False
    claude, cancel = program("claude", CLAUDE + 'open(here + "/pid", "w").write(str(os.getpid())); time.sleep(60)'), threading.Event()
    threading.Timer(0.8, cancel.set).start()
    started = time.monotonic()
    assert claude_setup.open_claude_code(claude, cancel) is False
    assert time.monotonic() - started < 2 and not Path(f"/proc/{(tmp_path / 'pid').read_text()}").exists()
    for nothing in ("", None, str(tmp_path / "gone.exe")):
        with pytest.raises(SetupError, match="Install it first"):
            claude_setup.open_claude_code(nothing, threading.Event())
    assert not claude_setup.signed_in(program("claude", 'say("garbage")')) and not claude_setup.signed_in("/nowhere")


def test_running_from_source_has_no_shortcuts():
    assert shortcuts.program() is None
    assert shortcuts.add(True, True) is False and shortcuts.runs_at_login() is False
    shortcuts.run_at_login(True), shortcuts.run_at_login(False), shortcuts.remove()


# --- the check-up ---

class FakeBrain:
    pixels = False

    def __init__(self):
        self.asked, self.closed, self.blind, self.wrong, self.delay, self.off = [], threading.Event(), False, None, 0.0, 0

    def answer(self, messages, schema, interrupted, max_tokens=500):
        self.asked.append((messages, schema))
        if self.delay:
            interrupted.wait(self.delay)
        if self.wrong is not None:
            return self.wrong
        assert len(messages) == 1 and messages[0]["role"] == "user", "a brain that remembers only gets the last message"
        content = messages[0]["content"]
        assert "JSON" in (content if isinstance(content, str) else content[0]["text"])
        if "story" in schema["properties"]:
            return {"story": "Once upon a time there was a ball. " * 12}
        if isinstance(content, str):
            click = {"action": "click", "id": int(re.search(r'\[(\d+)\] button "Save"', content)[1])}
            return {"thought": "Save it.", "do": [click] if self.pixels else click}
        if self.blind:
            raise BrainError("This model can't see pictures.")
        return self.look(content)

    def look(self, content):
        """Really finds the blue button in the picture, so the check's own arithmetic gets tested."""
        import base64
        import numpy as np
        from PIL import Image
        assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        picture = np.asarray(Image.open(io.BytesIO(base64.b64decode(content[1]["image_url"]["url"].split(",")[1]))).convert("RGB")).astype(int)
        assert picture.shape == (720, 1280, 3)
        ys, xs = np.nonzero((picture[:, :, 2] > 180) & (picture[:, :, 0] < 90))
        x, y = xs.mean() + self.off, ys.mean()
        assert ("1000" in content[0]["text"]) != self.pixels
        return {"x": x, "y": y} if self.pixels else {"x": round(x / 1.28), "y": round(y / 0.72)}

    def close(self):
        self.closed.set()


def jpeg(colours):
    from PIL import Image
    image = Image.new("RGB", (64, 36), colours[0])
    image.paste(colours[-1], (0, 0, 20, 20))
    file = io.BytesIO()
    image.save(file, "JPEG")
    return file.getvalue()


@pytest.fixture
def pc(monkeypatch):
    """A pretend PC on which everything works, until a test breaks something."""
    pytest.importorskip("numpy")
    made = types.SimpleNamespace(brain=FakeBrain(), status=types.SimpleNamespace(ok=True, label="Qwen3.5 9B", detail="Open WebUI at 127.0.0.1", fix=""),
                                 screen=Screen(Window(1, "Notepad", "notepad.exe", Rect(0, 0, 9, 9)), monitor=Rect(0, 0, 1920, 1080), jpeg=jpeg(["white", "navy"])),
                                 taskbar=14, hotkey=True, loudest=-40.0, installed=True, voices=["Zira"], results=[], loaded=[],
                                 natural=types.SimpleNamespace(possible=True, installed=lambda: True, load=lambda who: made.loaded.append(who)))

    def fake(name, **contents):
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**contents))

    class Ears:
        trouble, model = "", "small.en"
        def __init__(self, *a, **k): pass
        def loudest(self, cancel):
            if isinstance(made.loudest, Exception): raise made.loudest
            return made.loudest
        def microphones(self): return ["Blue Yeti"]
        def installed(self): return made.installed
        def download_size(self): return "about 480 MB"
    from sky.voice.ears import NO_MICROPHONE, QUIET, EarsError
    from sky.brain import actions, lines
    fake("sky.brain", brain_status=lambda s: made.status, open_brain=lambda s: made.brain, lines=lines, actions=actions)
    fake("sky.hands.desktop", WindowsDesktop=lambda control, settings, cover: types.SimpleNamespace(look=lambda picture: made.screen))
    fake("sky.hands.watcher", Watcher=lambda a, b: types.SimpleNamespace(start=lambda: None, close=lambda: None, set_hotkey=lambda keys: made.hotkey))
    fake("sky.voice.ears", Ears=Ears, EarsError=EarsError, NO_MICROPHONE=NO_MICROPHONE, QUIET=QUIET)
    fake("sky.voice.mouth", Mouth=lambda voice: types.SimpleNamespace(voices=lambda: made.voices, close=lambda: None, natural=made.natural))
    monkeypatch.setattr(doctor, "_taskbar", lambda control: made.taskbar)
    monkeypatch.setattr(doctor, "_already_running", lambda: False)
    monkeypatch.setattr(doctor, "_windows", lambda room: (True, "Windows 11 24H2, build 26100", ""))
    made.check = lambda cancel=None, **s: {c.name: c for c in doctor.run_checks(Settings(**s), made.results.append, cancel or threading.Event())}
    return made


def test_a_healthy_pc(pc):
    checks = pc.check()
    assert [c.name for c in pc.results] == ["Windows", "Brain", "Answers", "Speed", "Eyes", "Screen", "Buttons", "Hotkey", "Microphone",
                                            "Speech model", "Voice"]
    assert all(c.ok for c in pc.results), pc.results
    assert checks["Brain"].detail == "Qwen3.5 9B. Open WebUI at 127.0.0.1" and "1920 x 1080" in checks["Screen"].detail
    assert "tokens a second" in checks["Speed"].detail and "Read 14 things from the taskbar" in checks["Buttons"].detail
    assert "Ctrl+Alt+B" in checks["Hotkey"].detail and pc.brain.closed.wait(1)


@pytest.mark.parametrize("pixels", [False, True])
def test_eyes_are_measured_in_the_brains_own_units(pc, pixels):
    pc.brain.pixels = pixels
    for _ in range(4):
        assert pc.check()["Eyes"].ok
    pc.brain.off = 180
    eyes = pc.check()["Eyes"]
    assert eyes.ok is False and "next to the button" in eyes.detail


class Quick(FakeBrain):
    """Answers with commands, piece by piece, like Claude does."""
    pixels = streams = True
    says = "click {}"

    def stream(self, messages, interrupted):
        self.asked.append(messages)
        assert "JSON" not in str(messages)
        content = messages[-1]["content"]
        if isinstance(content, str):
            text = self.says.format(re.search(r'^(\d+) "Save"$', content, re.M)[1])
        else:
            found = self.look([{"text": ""}, content[0]])
            text = f"at {found['x']:.0f} {found['y']:.0f}"
        yield from (text[:4], text[4:], "")


def test_the_checkup_of_a_brain_that_answers_with_commands(pc):
    pc.brain = Quick()
    checks = pc.check(brain="claude")
    assert all(c.ok for c in pc.results), pc.results
    assert len(pc.brain.asked) == 3 and "found a button" in checks["Eyes"].detail
    pc.brain.off = 180
    assert "next to the button" in pc.check()["Eyes"].detail
    pc.brain.says = "note Hm, {}"
    assert "not with the command" in pc.check()["Answers"].detail
    pc.brain.says = "click 1000{}"
    assert "wrong button" in pc.check()["Answers"].detail


@pytest.mark.parametrize("fix, brain, words", [("install", "claude", "choose Install"), ("sign_in", "claude", "choose Open Claude Code"), ("", "local", "Qwen3.5")])
def test_no_brain_skips_what_needs_one(pc, fix, brain, words):
    pc.status = types.SimpleNamespace(ok=False, label="Nobody home", detail="", fix=fix)
    checks = pc.check(brain=brain)
    assert checks["Brain"].ok is False and words in checks["Brain"].hint and checks["Brain"].detail == "Nobody home"
    assert [checks[name].ok for name in ("Answers", "Speed", "Eyes")] == [None] * 3 and checks["Screen"].ok


@pytest.mark.parametrize("wrong", [{}, {"thought": "x"}, {"thought": "x", "do": {"action": "click", "id": "2"}}, {"do": 3}, []])
def test_answers_in_the_wrong_form(pc, wrong):
    pc.brain.wrong = wrong
    checks = pc.check()
    assert checks["Answers"].ok is False and "not in the form" in checks["Answers"].detail and checks["Eyes"].ok is False


def test_things_that_are_broken(pc, monkeypatch):
    pc.brain.blind, pc.taskbar, pc.hotkey, pc.installed, pc.voices, pc.loudest = True, 0, False, False, [], -90.0
    pc.screen = Screen(None, monitor=Rect(0, 0, 9, 9), jpeg=jpeg(["black"]))
    pc.natural.installed = lambda: False
    checks = pc.check()
    assert "can't see pictures" in checks["Eyes"].detail and "one flat color" in checks["Screen"].detail
    assert "didn't list" in checks["Buttons"].detail and "Another program uses Ctrl+Alt+B" in checks["Hotkey"].detail
    assert (checks["Speech model"].ok, checks["Voice"].ok, checks["Microphone"].ok) == (None, None, None)
    pc.voices, pc.natural.possible = ["Zira"], False
    checks = pc.check()
    assert checks["Voice"] == doctor.Check("Voice", True, "1 of Windows' voices. This processor is too old for the better ones.") and not pc.loaded
    from sky.voice.ears import EarsError
    pc.loudest = EarsError("Plug it back in.")
    checks = pc.check(ears=True)
    assert checks["Microphone"] == doctor.Check("Microphone", False, "Plug it back in.") and checks["Speech model"].ok is False
    pc.screen = Screen(None, monitor=Rect(0, 0, 9, 9), blocked="Windows is asking for permission")
    assert pc.check()["Screen"].detail == "Windows is asking for permission"


def test_a_crash_or_a_hang_only_costs_its_own_check(pc, monkeypatch):
    def crash(*_):
        raise ZeroDivisionError("oops")
    monkeypatch.setitem(sys.modules, "sky.hands.watcher", types.SimpleNamespace(Watcher=crash))
    monkeypatch.setattr(doctor, "_screen", lambda room: time.sleep(30))
    run = doctor._try
    monkeypatch.setattr(doctor, "_try", lambda name, seconds, work, room, cancel: run(name, 0.3 if name == "Screen" else seconds, work, room, cancel))
    checks = pc.check()
    assert "broke down (ZeroDivisionError: oops)" in checks["Hotkey"].detail and "No answer after" in checks["Screen"].detail
    assert checks["Voice"].ok and len(checks) == 11


def test_cancelling_the_checkup(pc):
    pc.brain.delay, cancel = 20, threading.Event()
    threading.Timer(0.3, cancel.set).start()
    started = time.monotonic()
    assert list(pc.check(cancel)) == ["Windows", "Brain"] and time.monotonic() - started < 5
    assert pc.brain.closed.wait(1)


def test_the_app_knows_best_about_its_own_hotkey(pc, monkeypatch):
    pc.hotkey = False
    assert all(c.ok for c in doctor.run_checks(Settings(), print, threading.Event(), hotkey_works=True))
    monkeypatch.setattr(doctor, "_already_running", lambda: True)
    assert "that's running" in pc.check()["Hotkey"].detail


def test_check_to_file(pc, monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "HOME", tmp_path / "data")
    assert doctor.check_to_file(Settings()) == 0
    text = (tmp_path / "data/check.txt").read_text("utf-8")
    assert text.startswith("Sky ") and "\nok    Brain: Qwen3.5 9B" in text and text.endswith("Everything works\n")
    pc.hotkey = False
    assert doctor.check_to_file(Settings()) == 1
    assert "WRONG Hotkey: Another program uses Ctrl+Alt+B\n      Choose another" in (tmp_path / "data/check.txt").read_text("utf-8")


# --- the build ---

@pytest.fixture(scope="module")
def build():
    import importlib.util
    spec = importlib.util.spec_from_file_location("sky_build", ROOT / "packaging/build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_wheel_is_pinned_and_has_a_licence(build):
    lines = [line for line in (ROOT / "packaging/windows.txt").read_text().splitlines() if line and not line.startswith("#")]
    assert len(build.wheels()) == len(lines) >= 20
    table = (ROOT / "THIRD_PARTY.md").read_text("utf-8")
    assert [name for name, _, _ in build.wheels() if f"{name}.txt" not in table] == []


def test_what_goes_in_and_what_stays_out(build):
    assert build.wanted("PySide6/QtCore.pyd") and build.wanted("PySide6/plugins/platforms/qwindows.dll") and build.wanted("httpx/_client.py")
    for path in ("PySide6/Qt6Quick.dll", "PySide6/support/__init__.py", "PySide6/plugins/platforms/qoffscreen.dll", "numpy/ma/tests/test_core.py",
                 "ctranslate2/cudnn64_9.dll", "onnxruntime/capi/onnxruntime.dll", "cffi/api.py", "PySide6/QtCore.pyi", "comtypes/test/__init__.py"):
        assert not build.wanted(path), path


def test_bytecode_runs_and_notices_edits(build, tmp_path):
    source = b"answer = 6 * 7\n"
    (tmp_path / "quiet.pyc").write_bytes(build.bytecode(source, "quiet.py", check=False))
    (tmp_path / "edited.py").write_bytes(b"answer = 1\n")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / f"__pycache__/edited.{sys.implementation.cache_tag}.pyc").write_bytes(build.bytecode(source, "edited.py", check=True))
    code = "import sys; sys.path.insert(0, sys.argv[1]); import quiet, edited; print(quiet.answer, edited.answer)"
    assert subprocess.run([sys.executable, "-B", "-c", code, tmp_path], capture_output=True, text=True).stdout == "42 1\n"


def test_code_that_is_not_in_the_folder_is_noticed(build, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "OUT", tmp_path)
    (tmp_path / "runtime/packages/PySide6").mkdir(parents=True)
    (tmp_path / "runtime/packages/httpx").mkdir()
    (tmp_path / "runtime/packages/PySide6/QtGui.pyd").touch()
    with zipfile.ZipFile(tmp_path / "runtime/python312.zip", "w") as archive:
        archive.writestr("json/__init__.pyc", b""), archive.writestr("ast.pyc", b"")
    (tmp_path / "app/sky/voice").mkdir(parents=True)
    (tmp_path / "app/sky/__init__.py").write_text("VERSION = 1")
    (tmp_path / "app/sky/voice/__init__.py").touch()
    main = tmp_path / "app/sky/main.py"
    main.write_text("import json, ast, winreg, httpx\nfrom PySide6 import QtGui\nfrom PySide6.QtGui import QIcon\nfrom . import VERSION, voice\nfrom .voice import main\n"
                    .replace("from .voice import main\n", ""))
    build.check_imports()
    main.write_text("import yaml\nfrom PySide6 import QtSvg\nfrom .agent import Agent\nfrom .voice import throat\nfrom . import nothing")
    with pytest.raises(SystemExit) as caught:
        build.check_imports()
    assert all(word in str(caught.value) for word in ("yaml", "PySide6.QtSvg", ".agent", ".voice", ".nothing"))


def test_the_icon_has_every_size(build):
    from PIL import Image
    data = build.icon()
    count = struct.unpack_from("<HHH", data)[2]
    entries = [struct.unpack_from("<BBBBHHII", data, 6 + 16 * i) for i in range(count)]
    assert [e[0] or 256 for e in entries] == [16, 20, 24, 32, 40, 48, 64, 256]
    assert [data[e[7]:e[7] + 4] == b"\x89PNG" for e in entries] == [False] * 7 + [True]
    icon = Image.open(io.BytesIO(data))
    for size in icon.info["sizes"]:
        icon.size = size
        assert icon.copy().convert("RGBA").getpixel((size[0] // 2, size[1] // 2))[3] == 255


@pytest.mark.skipif(not shutil.which("x86_64-w64-mingw32-gcc"), reason="needs MinGW")
def test_the_launcher_builds_and_needs_only_windows(build, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "WORK", tmp_path)
    monkeypatch.setattr(build, "OUT", tmp_path)
    build.build_launcher("1.2.3", 90)
    exe = tmp_path / "Sky.exe"
    data = exe.read_bytes()
    names = {name.lower() for name in build.dll_names(exe)}
    assert {name for name in names if not name.startswith("api-ms-win-crt-")} <= {"kernel32.dll", "msvcrt.dll", "shell32.dll", "user32.dll"}     # the first are Windows' too
    assert struct.unpack_from("<H", data, struct.unpack_from("<I", data, 60)[0] + 24 + 68)[0] == 2, "a window program, not a console one"
    assert b"PerMonitorV2" in data and "Copyright (c) 2026".encode("utf-16-le") in data and "1.2.3".encode("utf-16-le") in data


def test_the_readme_says_what_it_must():
    text = (ROOT / "README.md").read_text("utf-8")
    for needed in ("Ctrl+Alt+B", "code.claude.com/docs/en/legal-and-compliance", "API key", "Qwen3.5", "Skydive", "Open WebUI", "LM Studio", "Ollama",
                   "not included", "Anthropic", "SmartScreen", "uv run"):
        assert needed in text, needed
    assert not re.search("[\U0001F000-\U0001FAFF]", text) and "badge" not in text and len(text.split()) < 1500


@pytest.mark.parametrize("name", ["README.md", "CONTRIBUTING.md", "SECURITY.md", "DESIGN.md", "THIRD_PARTY.md", "docs/RELEASING.md"])
def test_every_link_to_a_file_leads_to_one(name):
    text = (ROOT / name).read_text("utf-8")
    links = [link for link in re.findall(r"\]\(([^)#\s]+)", text) if not link.startswith(("http", "../../"))]
    assert all((ROOT / name).parent.joinpath(link).exists() for link in links), links
    assert not re.search(r"/home/|[A-Z]:\\Users\\", text, re.I), "somebody's own folder"


def test_the_readme_for_notepad(build):
    text = build.for_notepad((ROOT / "README.md").read_text("utf-8"), "somebody/sky")
    assert "![" not in text and ".gif" not in text and "Releases (https://github.com/somebody/sky/releases/latest)" in text and "THIRD_PARTY.txt" in text
    assert "github.com//" not in build.for_notepad((ROOT / "README.md").read_text("utf-8"), "") and "](.." not in text
    assert text.count("\r\n") == text.count("\n")


def test_the_source_runs_with_what_is_in_the_download():
    import tomllib
    locked = {each["name"]: each.get("version") for each in tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))["package"]}
    shipped = dict(re.findall(r"^([\w.-]+)==([\w.]+)", (ROOT / "packaging/windows.txt").read_text("utf-8"), re.M))
    assert len(shipped) > 15 and {name: locked.get(name) for name in shipped} == shipped, "uv lock --upgrade-package NAME==VERSION"


def test_the_version_is_in_the_list_of_what_is_new():
    from sky import __version__
    assert re.search(rf"^## {re.escape(__version__)}$", (ROOT / "CHANGELOG.md").read_text("utf-8"), re.M)


def test_every_service_can_be_picked():
    from sky.brain.services import SERVICES
    from sky.config import CHOICES
    assert {each.id for each in SERVICES} == set(CHOICES["brain_service"])


def test_the_libraries_inside_python_have_their_notices():
    text = (ROOT / "packaging/licenses/python.txt").read_text("utf-8")
    for name in ("libffi", "Expat", "libmpdec", "zlib", "OpenSSL"):
        assert re.search(rf"^{name}$", text, re.M), name
    assert "Version 2.0, January 2004" in text and "Stefan Krah" in text


def test_nothing_in_here_is_about_one_persons_computer():
    """Paths of the machine it was made on, and tools that only exist there."""
    odd = re.compile(r"/home/(?!Ann|ann)\w+/|/opt/|\\opt\\|\bwpy\b|winshim", re.I)
    files = [path for folder in ("sky", "tests", "packaging", "docs", ".github") for path in (ROOT / folder).rglob("*") if path.suffix in (".py", ".md", ".yml", ".txt", ".c", ".manifest")]
    found = [path.name for path in [*files, *ROOT.glob("*.md"), ROOT / "pyproject.toml"] if path != Path(__file__) and odd.search(path.read_text("utf-8", "replace"))]
    assert files and found == []
