# /// script
# requires-python = "==3.12.*"
# dependencies = ["pillow>=11"]
# ///
"""Builds what people download: dist/Sky/ and the zip of it. Works on Windows and on Linux.

    uv run packaging/build.py                   downloads everything it needs
    uv run packaging/build.py --python DIR      uses a Windows Python that is already unpacked
    uv run packaging/build.py --lock            looks up the checksums again after a version in windows.txt changed

Nothing is trusted by name: the wheels in windows.txt and the Python release below are pinned by SHA-256. The only
thing compiled here is launcher.c, with MinGW.

The result:
    Sky.exe         the launcher
    runtime/        Python, and the packages in runtime/packages
    app/sky/        our own code, as source, so anyone can read it or change it
    licenses/       the full licence texts of everything bundled; THIRD_PARTY.txt says which is which
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import importlib.util
import io
import json
import marshal
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import warnings
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WORK = ROOT / "build"
DIST = ROOT / "dist"
OUT = DIST / "Sky"

PYTHON_RELEASE = "20260718"
PYTHON_FILE = f"cpython-3.12.13+{PYTHON_RELEASE}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
PYTHON_SHA256 = "0d422a1439ec308e03f47df551bc30f5994727c456e414b026d202bcda9b7c1c"
PYTHON_DLL_SHA256 = "70713cbbbcacd1ca70f802e87683d85aea185da1aae9bd31d6c02be51cfee819"
PYTHON_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/"
              f"{PYTHON_RELEASE}/{PYTHON_FILE.replace('+', '%2B')}")

# Parts of Python nobody needs here. _wmi goes on purpose: without it Python asks Windows for its version directly
# instead of through a service that hangs for seconds on some PCs.
STDLIB_DROP = ("test", "idlelib", "tkinter", "turtledemo", "turtle.py", "ensurepip", "lib2to3", "pydoc_data", "venv",
               "msilib", "curses", "sqlite3", "site-packages", "__pycache__", "__phello__", "__hello__.py")
DLLS_DROP = ("_test*", "_ctypes_test*", "_tkinter*", "tcl*", "tk*", "_msi*", "_sqlite3*", "sqlite3*", "_wmi*")

# For the big packages, only what is listed here goes in. Paths are inside the wheel.
ONLY = {
    "PySide6": ("__init__.py", "_config.py", "_git_pyside_version.py", "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd",
                "Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "pyside6.abi3.dll", "plugins/platforms/qwindows.dll",
                "plugins/styles/qmodernwindowsstyle.dll", "plugins/imageformats/qjpeg.dll",
                "plugins/imageformats/qico.dll"),
    "shiboken6": ("*.py", "Shiboken.pyd", "shiboken6.abi3.dll"),
    "ctranslate2": ("*.py", "models/*.py", "_ext.*.pyd", "ctranslate2.dll", "libiomp5md.dll"),
    "onnxruntime": ("__init__.py", "capi/*.py", "capi/onnxruntime_pybind11_state.pyd"),
    "_sounddevice_data": ("__init__.py", "portaudio-binaries/libportaudio64bit.dll"),
    "cffi": (),                                             # sounddevice needs only the compiled half of it
}
DROP = ("*/tests/*", "comtypes/test/*", "*.pyi", "*/py.typed", "*.lib", "*.pdb", "*.h", "*.c", "*.cpp", "*.pyx",
        "*.pxd", "*.pxi", "*.a", "numpy/f2py/*", "numpy/typing/*", "numpy/_pyinstaller/*", "numpy/conftest.py",
        "numpy/_core/_simd.*", "numpy/_core/*_tests.*.pyd", "ctranslate2/converters/*", "ctranslate2/specs/*",
        "PIL/_avif*", "PIL/_webp*", "PIL/_imagingtk*", "PIL/_imagingcms*")
SOURCE_STAYS = ("PySide6", "shiboken6")     # LGPL: easy to read, easy to replace

# Microsoft's C++ runtime. One copy, from the PySide6 wheel, where every DLL in the process finds it.
VC_RUNTIME = ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll")

STAND_INS = {
    "av": '"""An empty stand-in. faster-whisper imports PyAV to open sound files; Sky hands it sound straight\n'
          'from the microphone, so 80 MB of video codecs can stay at home."""\n',
    "huggingface_hub": '"""An empty stand-in. faster-whisper imports this to download models; Sky does that itself, '
                       'see\nsky/voice/ears.py."""\n',
    "comtypes/gen": '"""comtypes writes Python versions of the Windows interfaces it uses in here. In Sky that '
                    'happens in the\ndata folder, because the program folder may be read-only."""\nimport os\n\n'
                    '__path__ = [os.path.join(os.environ["SKY_HOME"], "com")]\n'
                    'os.makedirs(__path__[0], exist_ok=True)\n',
}

# DLLs that are part of every Windows 10 and 11. Anything else has to be in the folder, or the app would only start
# on PCs where some other program happened to install it.
WINDOWS_DLLS = set("""
advapi32 authz bcrypt bcryptprimitives cfgmgr32 combase comctl32 comdlg32 crypt32 d2d1 d3d11 d3d12 d3d9 dbghelp dnsapi dwmapi
dwrite dxgi gdi32 icuuc imagehlp imm32 iphlpapi kernel32 mpr mscms msvcrt ncrypt netapi32 ntdll ole32 oleaut32
pdh powrprof propsys psapi rpcrt4 secur32 setupapi shell32 shlwapi ucrtbase uiautomationcore user32 userenv uxtheme version winhttp
winmm wintrust ws2_32 wtsapi32
""".split())
BUILT_INTO_PYTHON = {"msvcrt", "winreg", "nt", "_winapi"} | set(sys.builtin_module_names)


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    options.add_argument("--python", type=Path, help="an unpacked Windows Python 3.12 from python-build-standalone")
    options.add_argument("--lock", action="store_true", help="refresh the checksums in windows.txt and stop")
    chosen = options.parse_args()
    if sys.version_info[:2] != (3, 12):
        sys.exit("The bytecode has to match the Python inside, so please run this with 3.12: uv run packaging/build.py")
    if chosen.lock:
        return lock()

    started = time.time()
    (WORK / "downloads").mkdir(parents=True, exist_ok=True)
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "sky/__init__.py").read_text("utf-8"))[1]
    python = chosen.python or fetch_python()
    library = python / "python312.dll"
    if not library.is_file() or hashlib.sha256(library.read_bytes()).hexdigest() != PYTHON_DLL_SHA256:
        sys.exit(f"{python} isn't the Windows Python 3.12 from python-build-standalone {PYTHON_RELEASE}.")

    if OUT.exists():
        shutil.rmtree(OUT)
    runtime, licenses = OUT / "runtime", OUT / "licenses"
    licenses.mkdir(parents=True)
    add_python(python, runtime, licenses)
    for name, pinned, sha in wheels():
        print(f"  {name} {pinned}")
        add_wheel(fetch_wheel(name, pinned, sha), name, runtime, licenses)
    for name, text in STAND_INS.items():
        write(runtime / "packages" / name / "__init__.py", text)
    add_app()
    leave_only_bytecode(runtime / "packages")

    inside = longest_path()
    build_launcher(version, inside)
    check_dlls()
    check_imports()
    archive = pack(version)
    files = [p for p in OUT.rglob("*") if p.is_file()]
    print(f"Sky {version}: {len(files)} files, {sum(p.stat().st_size for p in files) / 1e6:.0f} MB unpacked, "
          f"{archive.stat().st_size / 1e6:.0f} MB zipped, longest path inside {inside} characters, "
          f"{time.time() - started:.0f} s\n{archive}")


def write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)


# --- downloads ---

def fetch(url: str, sha256: str, name: str) -> Path:
    """A file from the net or from the last build, checked either way."""
    path = WORK / "downloads" / name
    for attempt in range(4):
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256:
            return path
        try:
            with urllib.request.urlopen(url, timeout=60) as reply, path.open("wb") as file:
                shutil.copyfileobj(reply, file)
        except OSError as problem:
            if attempt == 3:
                sys.exit(f"Can't download {url}: {problem}")
            time.sleep(2 ** attempt)
    path.unlink(missing_ok=True)
    sys.exit(f"{name} doesn't have the checksum it should have. Someone changed it, so the build stops here.")


def fetch_python() -> Path:
    folder = WORK / f"python-{PYTHON_RELEASE}"
    if not (folder / "python/python312.dll").is_file():
        shutil.rmtree(folder, ignore_errors=True)
        with tarfile.open(fetch(PYTHON_URL, PYTHON_SHA256, PYTHON_FILE)) as archive:
            archive.extractall(folder, filter="data")
    return folder / "python"


def wheels() -> list[tuple[str, str, str]]:
    text = (HERE / "windows.txt").read_text("utf-8")
    return re.findall(r"^([\w.-]+)==([\w.]+) --hash=sha256:(\w{64})$", text, re.M)


def about(name: str, version: str) -> list[dict]:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=60) as reply:
        return json.load(reply)["urls"]


def fetch_wheel(name: str, version: str, sha256: str) -> Path:
    cached = WORK / "downloads" / f"{name}-{version}.whl"
    if cached.exists() and hashlib.sha256(cached.read_bytes()).hexdigest() == sha256:
        return cached
    for file in about(name, version):
        if file["digests"]["sha256"] == sha256:
            return fetch(file["url"], sha256, cached.name)
    sys.exit(f"PyPI has no {name} {version} with the checksum in windows.txt.")


def lock() -> None:
    """Point windows.txt at the wheels for 64-bit Windows and Python 3.12 of the versions it names."""
    def fits(filename: str) -> bool:
        if not filename.endswith(("-any.whl", "win_amd64.whl")):
            return False
        python, abi, _ = filename[:-4].split("-")[-3:]
        if "abi3" in abi.split("."):
            return any(re.fullmatch(r"cp3(\d+)", tag) and int(tag[3:]) <= 12 for tag in python.split("."))
        return python == abi == "cp312" or abi == "none" and "py3" in python.split(".")

    path = HERE / "windows.txt"
    lines = []
    for line in path.read_text("utf-8").splitlines():
        if pinned := re.match(r"([\w.-]+)==([\w.]+)", line):
            files = sorted((f for f in about(*pinned.groups()) if fits(f["filename"])),
                           key=lambda f: "win_amd64" not in f["filename"])
            if not files:
                sys.exit(f"{pinned[0]} has no wheel for Windows and Python 3.12.")
            line = f"{pinned[0]} --hash=sha256:{files[0]['digests']['sha256']}"
        lines.append(line)
    path.write_text("\n".join(lines) + "\n", "utf-8")


# --- putting it together ---

def bytecode(source: bytes, name: str, check: bool) -> bytes:
    """A .pyc that doesn't care about file dates, which a zip doesn't keep. With check it still notices edits."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        code = compile(source, name, "exec", dont_inherit=True)
    return (importlib.util.MAGIC_NUMBER + struct.pack("<I", 0b11 if check else 0b01)
            + importlib.util.source_hash(source) + marshal.dumps(code))


def add_python(python: Path, runtime: Path, licenses: Path) -> None:
    runtime.mkdir()
    for name in ("python312.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copyfile(python / name, runtime / name)
    for path in sorted((python / "DLLs").iterdir()):
        if path.suffix in (".pyd", ".dll") and not any(fnmatch.fnmatch(path.name, p) for p in DLLS_DROP):
            shutil.copyfile(path, runtime / path.name)
    texts = [(python / "LICENSE.txt").read_text("utf-8", "replace"), (HERE / "licenses" / "python.txt").read_text("utf-8")]        # its own, and those of what is inside
    write(licenses / "python.txt", ("\n\n" + "=" * 100 + "\n\n").join(text.strip() for text in texts) + "\n")

    library = python / "Lib"
    with zipfile.ZipFile(runtime / "python312.zip", "w") as archive:        # not compressed: it starts faster
        for path in sorted(library.rglob("*.py")):
            inside = path.relative_to(library)
            if inside.parts[0] not in STDLIB_DROP and not {"test", "tests", "__pycache__"} & set(inside.parts):
                info = zipfile.ZipInfo(inside.with_suffix(".pyc").as_posix(), DATE)
                archive.writestr(info, bytecode(path.read_bytes(), inside.as_posix(), check=False))

    # With this file next to python312.dll, Python loads code from these places and nowhere else.
    write(runtime / "python312._pth", "python312.zip\n.\npackages\n..\\app\n")


def wanted(path: str) -> bool:
    top, _, rest = path.partition("/")
    if any(fnmatch.fnmatch(path, pattern) for pattern in DROP):
        return False
    return top not in ONLY or any(fnmatch.fnmatch(rest, p) and p.count("/") == rest.count("/") for p in ONLY[top])


def add_wheel(wheel: Path, name: str, runtime: Path, licenses: Path) -> None:
    texts = []
    with zipfile.ZipFile(wheel) as archive:
        for info in sorted(archive.infolist(), key=lambda info: info.filename):
            path = info.filename
            top, _, rest = path.partition("/")
            if info.is_dir() or not PurePosixPath(path).parts or ".." in PurePosixPath(path).parts:
                continue
            if top.endswith(".dist-info"):
                if re.search(r"licen[cs]e|copying|notice", rest, re.I):
                    texts.append((rest, archive.read(info).decode("utf-8", "replace")))
                continue
            if top.endswith(".data"):                       # the parts of a wheel that go somewhere else
                kind, _, path = rest.partition("/")
                if kind not in ("purelib", "platlib"):
                    continue
            if wanted(path):
                write(runtime / "packages" / path, archive.read(info))
            elif name == "pyside6-essentials" and PurePosixPath(path).name in VC_RUNTIME:
                write(runtime / PurePosixPath(path).name, archive.read(info))
            if re.fullmatch(r"\w+/(LICENSE|ThirdPartyNotices\.txt)", path):     # onnxruntime keeps them here
                texts.append((path, archive.read(info).decode("utf-8", "replace")))
    ours = HERE / "licenses" / f"{name}.txt"                # for wheels that forgot theirs
    if ours.exists():
        texts.append((ours.name, ours.read_text("utf-8")))
    if not texts:
        sys.exit(f"{name} has no licence text. Add packaging/licenses/{name}.txt.")
    write(licenses / f"{name}.txt", ("\n\n" + "=" * 100 + "\n\n").join(text.strip() for _, text in texts) + "\n")


def add_app() -> None:
    for path in sorted((ROOT / "sky").rglob("*")):
        inside = path.relative_to(ROOT)
        if path.is_file() and "__pycache__" not in inside.parts:
            write(OUT / "app" / inside, path.read_bytes())
            if path.suffix == ".py":
                write(OUT / "app" / inside.parent / "__pycache__" / f"{path.stem}.cpython-312.pyc",
                      bytecode(path.read_bytes(), f"app/{inside.as_posix()}", check=True))
    origin = os.environ.get("SKY_ORIGIN") or os.environ.get("GITHUB_REPOSITORY", "")
    if re.fullmatch(r"[\w.-]+/[\w.-]+", origin):           # where to ask for a newer version, see sky/updates.py
        sys.path.insert(0, str(ROOT))
        from sky.updates import fingerprint
        write(OUT / "app/sky/origin.txt", f"{origin}\n{fingerprint(OUT / 'app/sky')}\n")
    for name in ("LGPL-3.0.txt", "GPL-3.0.txt"):
        shutil.copyfile(HERE / "licenses" / name, OUT / "licenses" / name)
    # .txt, because double-clicking a .md on most PCs only gets you the question which app to open it with
    for name in ("README.md", "LICENSE", "THIRD_PARTY.md"):
        write(OUT / f"{name.removesuffix('.md')}.txt", for_notepad((ROOT / name).read_text("utf-8"), origin))


def for_notepad(text: str, origin: str) -> str:
    """Without the pictures, and with links that lead somewhere outside of GitHub, too."""
    text = re.sub(r"^!\[[^\]]*\]\([^)]*\)\n+(?:\*[^*\n]+\*\n+)?", "", text, flags=re.M)
    there = f"https://github.com/{origin}" if origin else ""
    text = re.sub(r"\[([^\]]+)\]\(\.\./\.\./([^)]*)\)", lambda link: f"{link[1]} ({there}/{link[2]})" if there else link[1], text)
    text = re.sub(r"\[([\w.]+)\]\(\1\)", lambda link: f"{link[1]} ({there}/blob/main/{link[1]})" if there and link[1] in ("DESIGN.md", "CONTRIBUTING.md") else link[1].replace(".md", ".txt") if link[1] == "THIRD_PARTY.md" else link[1], text)
    return text.replace("\n", "\r\n")


def leave_only_bytecode(packages: Path) -> None:
    for path in sorted(packages.rglob("*.py")):
        inside = path.relative_to(packages)
        if inside.parts[0] in SOURCE_STAYS:
            write(path.parent / "__pycache__" / f"{path.stem}.cpython-312.pyc",
                  bytecode(path.read_bytes(), inside.as_posix(), check=True))
        else:
            write(path.with_suffix(".pyc"), bytecode(path.read_bytes(), inside.as_posix(), check=False))
            path.unlink()


def longest_path() -> int:
    longest = max((str(p.relative_to(OUT)) for p in OUT.rglob("*")), key=len)
    if len(longest) > 110:
        sys.exit(f"Windows allows 260 characters for a whole path, and this one alone has {len(longest)}: {longest}")
    return len(longest)


# --- the launcher ---

def build_launcher(version: str, inside: int) -> None:
    prefix = "x86_64-w64-mingw32-"
    compiler = shutil.which(prefix + "gcc") or os.name == "nt" and shutil.which("gcc")
    resources = shutil.which(prefix + "windres") or os.name == "nt" and shutil.which("windres")
    if not compiler or not resources:
        sys.exit("The launcher needs MinGW-w64: apt install gcc-mingw-w64-x86-64, or on Windows "
                 "winget install BrechtSanders.WinLibs.POSIX.UCRT")
    (WORK / "launcher").mkdir(exist_ok=True)
    write(WORK / "launcher/sky.ico", icon())
    shutil.copyfile(HERE / "launcher.manifest", WORK / "launcher/launcher.manifest")
    numbers = ",".join((version.split(".") + ["0"] * 4)[:4])
    facts = {"CompanyName": "the Sky authors", "FileDescription": "Sky", "FileVersion": version,
             "InternalName": "Sky", "LegalCopyright": "Copyright (c) 2026 the Sky authors. MIT licence.",
             "OriginalFilename": "Sky.exe", "ProductName": "Sky", "ProductVersion": version}
    write(WORK / "launcher/launcher.rc", "\n".join([
        '1 ICON "sky.ico"', '1 24 "launcher.manifest"',
        f"1 VERSIONINFO FILEVERSION {numbers} PRODUCTVERSION {numbers} FILEOS 0x40004 FILETYPE 1",
        "BEGIN", 'BLOCK "StringFileInfo" BEGIN BLOCK "040904B0" BEGIN',
        *(f'VALUE "{key}", "{value}"' for key, value in facts.items()),
        "END END", 'BLOCK "VarFileInfo" BEGIN VALUE "Translation", 0x409, 1200 END', "END", ""]))
    subprocess.run([resources, "launcher.rc", "-O", "coff", "-o", "launcher.res"], cwd=WORK / "launcher", check=True)
    subprocess.run([compiler, "-municode", "-mwindows", "-Os", "-s", "-static", "-Wall", "-Wextra", "-Werror",
                    "-D_WIN32_WINNT=0x0A00", f"-DLONGEST={inside}",
                    "-Wl,--no-insert-timestamp,--dynamicbase,--nxcompat,--high-entropy-va",
                    str(HERE / "launcher.c"), "launcher.res", "-o", str(OUT / "Sky.exe")],
                   cwd=WORK / "launcher", check=True)


def icon() -> bytes:
    """packaging/icon.png in every size Windows asks for. Small ones as bitmaps, the big one as PNG."""
    from PIL import Image, ImageDraw
    if (HERE / "icon.png").exists():
        picture = Image.open(HERE / "icon.png").convert("RGBA")
    else:
        picture = Image.new("RGBA", (1024, 1024))
        draw = ImageDraw.Draw(picture)
        draw.ellipse((64, 64, 960, 960), fill=(38, 40, 52, 255))
        draw.ellipse((250, 190, 480, 380), fill=(255, 190, 120, 255))
    images = []
    for size in (16, 20, 24, 32, 40, 48, 64, 256):
        small = picture.resize((size, size), Image.Resampling.LANCZOS)
        if size == 256:
            file = io.BytesIO()
            small.save(file, "PNG", optimize=True)
            images.append((size, file.getvalue()))
        else:
            pixels = small.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes("raw", "BGRA")
            mask = bytes((size + 31) // 32 * 4 * size)      # all zero: the alpha channel does the work
            images.append((size, struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels) + len(mask),
                                             0, 0, 0, 0) + pixels + mask))
    offset = 6 + 16 * len(images)
    index = b""
    for size, data in images:
        index += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return struct.pack("<HHH", 0, 1, len(images)) + index + b"".join(data for _, data in images)


# --- checks ---

def dll_names(path: Path) -> list[str]:
    """The DLLs a program or DLL asks for, from its import table."""
    data = path.read_bytes()
    header = struct.unpack_from("<I", data, 60)[0]
    if data[:2] != b"MZ" or data[header:header + 4] != b"PE\0\0":
        sys.exit(f"{path} isn't a Windows program.")
    machine, sections = struct.unpack_from("<HH", data, header + 4)
    optional = header + 24
    if machine != 0x8664 or struct.unpack_from("<H", data, optional)[0] != 0x20B:
        sys.exit(f"{path} isn't for 64-bit Windows.")
    table = optional + struct.unpack_from("<H", data, header + 20)[0]
    places = [struct.unpack_from("<III", data, table + 40 * i + 12)[:3] for i in range(sections)]

    def find(address: int) -> int:
        return next(raw + address - start for start, size, raw in places if start <= address < start + size)

    names, imports = [], struct.unpack_from("<I", data, optional + 120)[0]
    while imports:
        name = struct.unpack_from("<I", data, find(imports) + 12)[0]
        if not name:
            break
        names.append(data[find(name):data.index(b"\0", find(name))].decode("ascii"))
        imports += 20
    return names


def check_dlls() -> None:
    """Every DLL anything asks for is either in the folder, where Windows will look, or part of Windows."""
    always = {p.name.lower() for folder in ("runtime", "runtime/packages/PySide6", "runtime/packages/shiboken6")
              for p in (OUT / folder).glob("*.dll")}
    missing = []
    for path in sorted(p for p in OUT.rglob("*") if p.suffix in (".dll", ".pyd", ".exe")):
        near = {p.name.lower() for p in path.parent.glob("*.dll")}
        if path.parent.parent.name == "packages":           # numpy and friends keep theirs in a folder next door
            near |= {p.name.lower() for p in path.parent.parent.glob("*.libs/*.dll")}
        near |= {p.name.lower() for p in (OUT / "runtime/packages").glob("*.libs/*.dll")}
        for name in dll_names(path):
            low = name.lower()
            if low not in always | near and not low.startswith(("api-ms-win-", "ext-ms-win-")) \
                    and low.removesuffix(".dll") not in WINDOWS_DLLS:
                missing.append(f"{path.relative_to(OUT)} needs {name}")
    if missing:
        sys.exit("These would only work on some PCs:\n" + "\n".join(missing))


def check_imports() -> None:
    """Everything our own code imports made it into the folder."""
    packages = OUT / "runtime/packages"
    have = {p.name.split(".")[0] for folder in (packages, OUT / "runtime", OUT / "app") for p in folder.iterdir()}
    with zipfile.ZipFile(OUT / "runtime/python312.zip") as archive:
        have |= {name.split("/")[0].split(".")[0] for name in archive.namelist()}
    missing = set()
    for path in (OUT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_bytes())):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [f"{node.module}.{alias.name}" if node.module == "PySide6" else node.module for alias in node.names]
            if isinstance(node, ast.ImportFrom) and node.level:     # from .agent import Agent
                base = path.parents[node.level - 1].joinpath(*(node.module or "").split("."))
                inside = ast.unparse(ast.parse((base / "__init__.py").read_bytes())) if (base / "__init__.py").exists() else None
                if not base.with_suffix(".py").exists() and (inside is None or any(
                        not (base / alias.name).exists() and not (base / f"{alias.name}.py").exists() and alias.name not in inside
                        for alias in node.names)):
                    missing.add(f"{path.relative_to(OUT / 'app')} imports {'.' * node.level}{node.module or node.names[0].name}")
            for name in names:
                top, _, rest = name.partition(".")
                there = (packages / "PySide6" / f"{rest.split('.')[0]}.pyd").exists() if top == "PySide6" and rest \
                    else top in have | BUILT_INTO_PYTHON
                if not there:
                    missing.add(f"{path.relative_to(OUT / 'app')} imports {name}")
    if missing:
        sys.exit("Not in the folder. Packages go in windows.txt, or in ONLY in build.py:\n" + "\n".join(sorted(missing)))


# --- the zip ---

DATE = (2026, 1, 1, 0, 0, 0)        # the same every time, so two builds of the same thing are the same


def pack(version: str) -> Path:
    path = DIST / f"Sky-{version}-windows.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for file in sorted(p for p in OUT.rglob("*") if p.is_file()):
            info = zipfile.ZipInfo(file.relative_to(DIST).as_posix(), DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, file.read_bytes())
    return path


if __name__ == "__main__":
    main()
