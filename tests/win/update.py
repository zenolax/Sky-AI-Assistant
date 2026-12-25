"""The whole way of an update, with the real program: look, fetch, unpack, hand over, and the new one starts in the old one's place.

Needs a built download: uv run packaging/build.py, then: python tests/win/update.py dist/Sky
"""
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

DRIVE = r"""
import sys, threading
from pathlib import Path
here = Path(sys.argv[1])
sys.path.insert(0, str(here / "app"))
from sky import updates
updates.API = sys.argv[2]
updates.origin = lambda: "somebody/sky"
assert updates.folder() == here
news = updates.look()
updates.unpack(updates.fetch(news, lambda done: None, threading.Event()), here)
updates.hand_over(here)
print("handed over", flush=True)
"""


def main() -> int:
    built = Path(sys.argv[1]).resolve()
    room = Path(tempfile.mkdtemp())
    here = room / "100% mine & yours, é" / "Sky (2)"
    shutil.copytree(built, here, ignore=shutil.ignore_patterns("data", ".update"))
    (here / "data").mkdir()
    (here / "data/settings.json").write_text('{"brain": "local", "wake_offered": true, "voice_offered": true, "updates_offered": true, "seen_version": "0.0.1"}')
    (here / "data/memory.txt").write_text("starfish on Discord is my friend Nora\n")
    (here / "KeePass.kdbx").write_text("somebody else's")
    archive = room / "new.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as file:
        for path in built.rglob("*"):
            name = path.relative_to(built).as_posix()
            if path.is_file() and not name.startswith(("data/", ".update/")):
                text = path.read_bytes()
                file.writestr("Sky/" + name, re.sub(rb'__version__ = "[^"]+"', b'__version__ = "99.0.0"', text) if name == "app/sky/__init__.py" else text)
    data = archive.read_bytes()

    class GitHub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_): pass

        def do_GET(self):
            body = data if self.path.endswith(".zip") else json.dumps({"tag_name": "v99.0.0", "assets": [{"name": "Sky-99.0.0-windows.zip", "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                "browser_download_url": f"http://127.0.0.1:{server.server_address[1]}/Sky.zip"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    script = room / "drive.py"
    script.write_text(DRIVE)
    began = time.monotonic()
    old = subprocess.run([sys.executable, str(script), str(here), f"http://127.0.0.1:{server.server_address[1]}"], env=os.environ | {"SKY_HOME": str(here / "data")}, capture_output=True, text=True, timeout=300)
    print(old.stdout, old.stderr[-1500:] if old.returncode else "")
    log = here / "data/log.txt"
    while time.monotonic() - began < 240 and not (log.exists() and " started" in log.read_text("utf-8", "replace")):
        time.sleep(.5)
    time.sleep(8)                       # it tidies up behind itself
    said = log.read_text("utf-8", "replace") if log.exists() else ""
    subprocess.run(["taskkill", "/f", "/im", "Sky.exe"], capture_output=True)
    good = {"it is the new one": b"99.0.0" in (here / "app/sky/__init__.py").read_bytes(), "it has started": " started" in said, "the data is still there": "Nora" in (here / "data/memory.txt").read_text(),
            "and what isn't ours": (here / "KeePass.kdbx").read_text() == "somebody else's", "nothing is left behind": not (here / ".update").exists(), "in the folder": sorted(os.listdir(here.parent)) == [here.name]}
    for what, fine in good.items():
        print("ok   " if fine else "FAIL ", what)
    print(f"in {time.monotonic() - began:.0f} s\n{said[-2500:]}")
    server.shutdown()
    return 0 if all(good.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
