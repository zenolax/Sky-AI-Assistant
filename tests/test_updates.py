"""Looking for a new version, and putting it in the place of the old one."""
import hashlib
import io
import json
import os
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from sky import config, updates
from sky.updates import News, UpdateError, newer


def packed(*names, prefix="Sky/"):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as file:
        for name in names or ("Sky.exe", "app/sky/__init__.py", "runtime/python312.dll"):
            file.writestr(prefix + name, f"new {name}")
    return data.getvalue()


@pytest.fixture
def github(monkeypatch, tmp_path):
    """GitHub, on this computer, with one release."""
    class Fake:
        version, archive, status, digest, name, asked = "9.1.0", packed(), 200, None, "", []

    fake = Fake()
    fake.asked = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass

        def do_GET(self):
            fake.asked.append((self.path, dict(self.headers)))
            if self.path.endswith(".zip"):
                return self.reply(200, fake.archive)
            name = fake.name or f"Sky-{fake.version}-windows.zip"
            digest = "sha256:" + hashlib.sha256(fake.archive).hexdigest() if fake.digest is None else fake.digest
            self.reply(fake.status, json.dumps({"tag_name": f"v{fake.version}", "assets": [{"name": "notes.txt"}, {
                "name": name, "size": len(fake.archive), "digest": digest, "browser_download_url": f"{updates.API}/get/{name}"}]}).encode())

        def reply(self, status, data):
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(updates, "API", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setattr(updates, "origin", lambda: "somebody/sky")
    monkeypatch.setattr(config, "HOME", tmp_path / "data")
    yield fake
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("version, than, yes", [("1.0.1", "1.0.0", True), ("v1.10.0", "1.9.9", True), ("1.0.0", "1.0.0", False), ("0.9", "1.0.0", False), ("2.0.0-beta", "1.0.0", False), ("banana", "1.0.0", False), ("1.0.0.1", "1.0.0", True)])
def test_what_is_newer(version, than, yes):
    assert newer(version, than) == yes


def test_a_copy_from_home_never_asks(monkeypatch):
    monkeypatch.setattr(updates, "_web", lambda: pytest.fail("it went on the internet"))
    assert updates.origin() == "" and updates.look() is None and not updates.possible()


def test_there_is_a_new_one(github):
    news = updates.look()
    assert (news.version, news.page) == ("9.1.0", "https://github.com/somebody/sky/releases/tag/v9.1.0") and news.size == len(github.archive)
    path, sent = github.asked[0]
    assert path == "/repos/somebody/sky/releases/latest" and not {"Authorization", "Cookie"} & set(sent) and sent["User-Agent"] == f"Sky/{updates.__version__}"
    seen = []
    archive = updates.fetch(news, seen.append, threading.Event())
    assert archive.read_bytes() == github.archive and seen[-1] == 1.0


@pytest.mark.parametrize("version, status, found", [(updates.__version__, 200, None), ("0.0.1", 200, None), ("9.9.9", 404, None)])
def test_there_is_none(github, version, status, found):
    github.version, github.status = version, status
    assert updates.look() is found


def test_no_connection(github, monkeypatch):
    monkeypatch.setattr(updates, "API", "http://127.0.0.1:9")
    with pytest.raises(UpdateError, match="Are you online"):
        updates.look()
    github.status = 500


def test_a_download_that_is_not_what_it_says(github):
    news = updates.look()
    with pytest.raises(UpdateError, match="isn't what it should be"):
        updates.fetch(news._replace(sha256="0" * 64), lambda done: None, threading.Event())
    github.archive += b"and something more"
    with pytest.raises(UpdateError, match="isn't what it should be"):
        updates.fetch(news, lambda done: None, threading.Event())
    github.digest = ""
    with pytest.raises(UpdateError, match="can't check it"):
        updates.fetch(updates.look(), lambda done: None, threading.Event())
    assert not list(config.HOME.glob("*.zip"))


def test_nobody_wants_it_any_more(github):
    stop = threading.Event()
    assert updates.fetch(updates.look(), lambda done: stop.set(), stop) is None and not list(config.HOME.glob("*.zip"))


def lay(folder, what, **more):
    for name, text in ({"Sky.exe": what, "app/sky/x.py": what, "runtime/python312.dll": what, "README.txt": what} | more).items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def contents(folder):
    return {path.relative_to(folder).as_posix(): path.read_text() for path in sorted(folder.rglob("*")) if path.is_file()}


def test_unpacking_inside_our_own_folder(tmp_path):
    here = tmp_path / "Sky"
    lay(here, "old", **{"data/memory.txt": "Nora"})
    archive = tmp_path / "x.zip"
    archive.write_bytes(packed())
    new = updates.unpack(archive, here)
    assert new == here / ".update/new" and (new / "app/sky/__init__.py").read_text() == "new app/sky/__init__.py" and not archive.exists() and (here / "Sky.exe").read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["Sky"], "nothing next to it, where other people's things are"


@pytest.mark.parametrize("bad", [packed("readme.txt"), packed("../../evil.exe"), packed("Sky.exe", "/etc/evil"), packed("Sky.exe", prefix="Other/"), packed("Sky.exe", "C:/evil.exe"), packed("Sky.exe", "..|evil.exe").replace(b"|", b"\\"), b"no zip"])
def test_what_does_not_belong_there_stays_out(tmp_path, bad):
    here = tmp_path / "in" / "Sky"
    here.mkdir(parents=True)
    archive = tmp_path / "x.zip"
    archive.write_bytes(bad)
    with pytest.raises(UpdateError):
        updates.unpack(archive, here)
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["Sky", "in"]


NOBODY = 2 ** 22 + 7        # no program has this number


@pytest.fixture
def started(monkeypatch):
    calls = []
    monkeypatch.setattr(updates.subprocess, "Popen", lambda what, **how: calls.append((what, how)))
    monkeypatch.setattr(updates._insist, "__defaults__", (.4,))
    return calls


def test_only_what_is_skys_changes_places(tmp_path, started, monkeypatch):
    monkeypatch.setenv("SKY_HOME", "somewhere")
    here = tmp_path / "100% mine & yours" / "Sky (2)"
    lay(here, "old", **{"data/memory.txt": "Nora", "KeePass.kdbx": "mine", "notes/a.txt": "mine too", "gone.txt": "only in the old one"})
    lay(here / ".update/new", "new", **{"licenses/a.txt": "new", "data/settings.json": "never"})
    assert updates.take_over(here, NOBODY)
    found = {name: text for name, text in contents(here).items() if not name.startswith(".update")}
    assert found == {"Sky.exe": "new", "app/sky/x.py": "new", "runtime/python312.dll": "new", "README.txt": "new", "licenses/a.txt": "new",
                     "data/memory.txt": "Nora", "KeePass.kdbx": "mine", "notes/a.txt": "mine too", "gone.txt": "only in the old one"}
    (what, how), = started
    assert what == [str(here / "Sky.exe")] and how["cwd"] == str(here) and "SKY_HOME" not in how["env"]
    updates.clean_up(here)
    assert not (here / ".update").exists() and contents(here) == found


@pytest.mark.parametrize("how", ["a full drive", "a file in use"])
def test_when_something_is_in_the_way_the_old_one_comes_back(tmp_path, started, monkeypatch, how):
    here = tmp_path / "Sky"
    lay(here, "old", **{"data/memory.txt": "Nora"})
    before = contents(here)
    lay(here / ".update/new", "new")
    do = getattr(updates, "_put") if how == "a full drive" else os.rename

    def broken(what, where):
        if where.name == "runtime" and (how == "a full drive" or where.parent == here and "soon" in str(what)):
            raise OSError(how)
        do(what, where)
    monkeypatch.setattr(updates if how == "a full drive" else updates.os, "_put" if how == "a full drive" else "rename", broken)
    assert not updates.take_over(here, NOBODY)
    updates.clean_up(here)
    assert contents(here) == before and started[0][0] == [str(here / "Sky.exe"), "--update-failed"]


def test_it_never_starts_before_the_old_one_has_ended(tmp_path, started):
    here = tmp_path / "Sky"
    lay(here, "old")
    lay(here / ".update/new", "new")
    assert not updates.take_over(here, os.getpid(), patience=.3), "this very program is still there"
    assert (here / "Sky.exe").read_text() == "old" and started[0][0][-1] == "--update-failed"


@pytest.mark.skipif(os.name == "nt", reason="there Sky.exe has to be a real program; see tests/win/update.py")
def test_the_new_one_has_to_say_that_it_is_well(tmp_path, monkeypatch):
    here = tmp_path / "Sky"

    def new(program):
        lay(here, "old")
        lay(here / ".update/new", "new")
        path = here / ".update/new/Sky.exe"
        path.write_text(f"#!{sys.executable}\n{program}")
        path.chmod(0o755)
    new("import sys, pathlib; (pathlib.Path(sys.argv[2]) / '.update/ready').touch()")
    updates.hand_over(here, patience=20)
    assert (here / ".update/new").exists()
    for broken in ("raise SystemExit(3)", "import time; time.sleep(60)"):
        new(broken)
        with pytest.raises(UpdateError, match="won't start on this PC"):
            updates.hand_over(here, patience=1)
        assert not (here / ".update").exists() and (here / "Sky.exe").read_text() == "old"


def test_whoever_has_changed_it_keeps_their_changes(tmp_path, monkeypatch):
    lay(tmp_path / "sky", "x = 1\n")
    print_ = updates.fingerprint(tmp_path / "sky")
    monkeypatch.setattr(updates, "_facts", lambda: ["somebody/sky", updates.fingerprint(updates.Path(updates.__file__).parent)])
    assert not updates.changed()
    monkeypatch.setattr(updates, "_facts", lambda: ["somebody/sky", print_])
    assert updates.changed()
    (tmp_path / "sky/app/sky/x.py").write_bytes(b"x = 1\r\n")
    assert updates.fingerprint(tmp_path / "sky") == print_, "an editor that only changes how lines end changes nothing"
    monkeypatch.setattr(updates, "_facts", lambda: [])
    assert not updates.changed()
