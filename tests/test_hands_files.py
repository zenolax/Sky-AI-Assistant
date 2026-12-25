"""Files without the File Explorer, on a real disk. Nothing may get lost."""
import os
import threading
import zipfile

import pytest

from sky.contracts import DesktopError, Interrupted
from sky.hands.files import MOST_TEXT, Files


@pytest.fixture
def home(tmp_path):
    for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "Bin"):
        (tmp_path / name).mkdir()
    return tmp_path


@pytest.fixture
def files(home):
    def bin_it(path):
        os.replace(path, home / "Bin" / os.path.basename(path))
    return Files(folder=lambda name: str(home if name == "home" else home / name.capitalize()), bin_it=bin_it)


def put(place, text="x"):
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(text)
    return place


def test_places(files, home):
    assert files.place("desktop/a.txt") == home / "Desktop/a.txt" and files.place("Downloads") == home / "Downloads"
    assert files.place("~/x/y.txt") == home / "x/y.txt" and files.place("home/x") == home / "x" and files.place("desktop\\sub\\a.txt") == home / "Desktop/sub/a.txt"
    assert files.place("desktop/../Documents/a.txt") == home / "Documents/a.txt"        # the judge sees where it really goes
    for bad in ("notes.txt", "", "//server/share/x", "\\\\server\\share", "\\\\?\\C:\\x", "desktop/a:b.txt", "desktop/con", "desktop/nul.txt", "desktop/a?.txt", "desktop/x. "):
        with pytest.raises(DesktopError):
            files.place(bad + "/y" if bad.endswith(" ") else bad)


def test_write_read_append(files, home):
    assert files.do("write", "desktop/new/todo.txt", "milk\n")[0].startswith("written to ")
    files.do("append", "desktop/new/todo.txt", "eggs")
    files.do("append", "desktop/new/todo.txt", "bread")
    said, text = files.do("read", "desktop/new/todo.txt", "")
    assert text.endswith("milk\neggs\nbread") and "15 characters" in said
    said, _ = files.do("write", "desktop/new/todo.txt", "gone")
    assert "Recycle Bin" in said and (home / "Bin/todo.txt").read_text() == "milk\neggs\nbread" and (home / "Desktop/new/todo.txt").read_text() == "gone"
    files.do("append", "desktop/fresh.txt", "first")
    assert (home / "Desktop/fresh.txt").read_text() == "first"


def test_reading_all_kinds(files, home):
    for name, raw in (("a.txt", "é".encode("utf-8-sig")), ("b.txt", "é".encode("utf-16")), ("c.txt", "é".encode("cp1252")), ("d.txt", b"\xc3\xa9")):
        (home / "Desktop" / name).write_bytes(raw)
        assert files.do("read", f"desktop/{name}", "")[1].endswith("\né"), name
    (home / "Desktop/p.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0")
    with pytest.raises(DesktopError, match="isn't a text file"):
        files.do("read", "desktop/p.png", "")
    with zipfile.ZipFile(home / "Desktop/w.docx", "w") as package:
        package.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Dear Ann &amp; Bob</w:t></w:r></w:p><w:p><w:t>Bye</w:t></w:p></w:document>")
    assert files.do("read", "desktop/w.docx", "")[1].endswith("Dear Ann & Bob\nBye")
    put(home / "Desktop/long.txt", "y" * (MOST_TEXT + 500))
    assert "[… and 500 more characters]" in files.do("read", "desktop/long.txt", "")[1]
    with pytest.raises(DesktopError, match="Something like it: long.txt"):
        files.do("read", "desktop/longer.txt", "")


def test_adding_keeps_the_way_it_is_written(files, home):
    (home / "Desktop/u.txt").write_bytes("a\n".encode("utf-16"))
    files.do("append", "desktop/u.txt", "é")
    assert (home / "Desktop/u.txt").read_bytes().decode("utf-16") == "a\né"
    (home / "Desktop/p.bin").write_bytes(b"\0\1\2")
    with pytest.raises(DesktopError, match="only add to text files"):
        files.do("append", "desktop/p.bin", "x")


def test_list_and_find(files, home):
    put(home / "Documents/taxes/Invoice March 2026.pdf")
    put(home / "Downloads/invoice.txt")
    put(home / "Downloads/.hidden invoice.txt")
    put(home / "Downloads/node_modules/invoice.js")
    said, text = files.do("list", "downloads", "")
    assert "2 things" in said and "node_modules/" in text and "invoice.txt, 1 B" in text and "hidden" not in text
    said, text = files.do("find", "invoice", "")
    assert said.startswith("2 found") and "Invoice March 2026.pdf" in text and "invoice.js" not in text
    assert files.do("find", "march invoice", "")[0].startswith("1 found") and files.do("find", "*.pdf", "documents")[0].startswith("1 found")
    assert files.do("find", "zebra", "") == ("nothing found.", "")
    with pytest.raises(DesktopError, match="There is no"):
        files.do("find", "x", "documents/nowhere")


def test_moving_and_copying_never_write_over_anything(files, home):
    a, b = put(home / "Desktop/a.txt", "A"), put(home / "Documents/a.txt", "B")
    for how in ("copy", "move"):
        with pytest.raises(DesktopError, match="already something called a.txt"):
            files.do(how, "desktop/a.txt", "documents")
    assert a.read_text() == "A" and b.read_text() == "B"
    assert files.do("copy", "desktop/a.txt", "documents/b.txt")[0].endswith("/Documents/b.txt") and a.exists()
    files.do("move", "desktop/a.txt", "pictures/holiday")           # no ending: a folder, not a new name
    assert (home / "Pictures/holiday/a.txt").read_text() == "A" and not a.exists()
    files.do("move", "pictures/holiday/a.txt", "pictures/holiday/A.txt")
    assert [p.name for p in (home / "Pictures/holiday").iterdir()] == ["A.txt"]
    files.do("copy", "pictures/holiday", "desktop")
    assert (home / "Desktop/holiday/A.txt").exists()
    with pytest.raises(DesktopError, match="can't go into itself"):
        files.do("move", "pictures/holiday", "pictures/holiday/inside")


def test_many_at_once(files, home):
    for n in range(3):
        put(home / f"Desktop/shot {n}.png")
    put(home / "Desktop/notes.txt")
    facts = files.facts("move", "desktop/*.png", "pictures/shots")
    assert len(facts.paths) == 3 and facts.target.endswith("/Pictures/shots")
    assert files.do("move", "desktop/*.png", "pictures/shots")[0].startswith("moved 3 things to ")
    assert sorted(p.name for p in (home / "Pictures/shots").iterdir()) == ["shot 0.png", "shot 1.png", "shot 2.png"] and (home / "Desktop/notes.txt").exists()
    put(home / "Desktop/shot 1.png", "new")
    put(home / "Desktop/shot 9.png", "new")
    with pytest.raises(DesktopError, match="already something"):
        files.do("move", "desktop/*.png", "pictures/shots")
    assert (home / "Desktop/shot 9.png").exists()               # all of it or nothing
    assert files.do("trash", "desktop/*.png", "")[0] == "2 things are in the Recycle Bin" and (home / "Bin/shot 9.png").exists()
    with pytest.raises(DesktopError, match="Nothing in desktop fits"):
        files.do("trash", "desktop/*.png", "")


def test_what_was_agreed_on_is_what_happens(files, home):
    """A yes is for the files that were named. One that came in the meantime isn't among them."""
    put(home / "Desktop/a.png")
    files.facts("trash", "desktop/*.png", "")
    put(home / "Desktop/b.png")
    with pytest.raises(DesktopError, match="Something changed there"):
        files.do("trash", "desktop/*.png", "")
    assert (home / "Desktop/a.png").exists()
    files.facts("write", "desktop/new.txt", "x")
    put(home / "Desktop/new.txt", "mine")
    with pytest.raises(DesktopError, match="Something changed there"):
        files.do("write", "desktop/new.txt", "x")
    assert (home / "Desktop/new.txt").read_text() == "mine"


def test_shortcuts_dont_fool_the_judge(files, home):
    (home / ".ssh").mkdir()
    put(home / ".ssh/id_rsa", "key")
    try:
        os.symlink(home / ".ssh", home / "Desktop/holiday")
    except OSError:
        pytest.skip("Windows only lets administrators and developers make links")
    assert files.facts("read", "desktop/holiday/id_rsa", "").paths[0].endswith("/.ssh/id_rsa")
    assert files.facts("write", "desktop/holiday/new.txt", "x").paths[0].endswith("/.ssh/new.txt")


def test_stopping_in_the_middle(home):
    stop = threading.Event()

    def check():
        if stop.is_set():
            raise Interrupted
    files = Files(check, folder=lambda name: str(home if name == "home" else home / name.capitalize()))
    put(home / "Desktop/a.txt")
    stop.set()
    for how, to in (("copy", "documents"), ("find", "")):
        with pytest.raises(Interrupted):
            files.do(how, "desktop/a.txt" if to else "a", to)
