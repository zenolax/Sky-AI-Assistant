"""The short language Claude answers in."""
import pytest

from sky.brain import actions as a
from sky.brain.lines import Lines, item
from sky.contracts import Element, Rect, Screen, Window

BOX = Element(3, "edit", "Text", Rect(0, 0, 100, 30))
SCREEN = Screen(Window(1, "Notepad", "notepad.exe", Rect(0, 0, 800, 600)), elements=(BOX, Element(12, "button", "Save", Rect(0, 50, 100, 80))))


def commands(text, piece=0):
    """Everything in an answer, handed over whole or a few letters at a time."""
    lines, found = Lines(), []
    for n in range(0, len(text), piece or max(len(text), 1)):
        lines.feed(text[n:n + (piece or len(text))])
        while command := lines.next():
            found.append(command)
    lines.ended = True
    while command := lines.next():
        found.append(command)
    return found


def meant(line):
    """The action behind one line, checked the way the agent does it."""
    [command] = commands(line)
    return a.to_action(item(command), "", SCREEN, True, False, (1280, 720), True)


@pytest.mark.parametrize("line, action", [
    ("click 12", a.Click(12)), ("click 12 double", a.Click(12, "double")), ("click [12] right", a.Click(12, "right")), ('click "Save" in "Save as"', a.Click(0, name="Save", window="Save as")),
    ('type 3 "hello" clear enter', a.Type(3, "hello", True, True)), ('type "hello\\nyou"', a.Type(0, "hello\nyou")), ('type "x" into "File name:" enter in "Save as"', a.Type(0, "x", False, True, name="File name:", window="Save as")),
    ('type "say \\"hi\\"" into 3', a.Type(3, 'say "hi"')), ("type enter", a.Type(0, "", False, True)),
    ("key ctrl+s", a.Key("ctrl+s")), ("key Ctrl + S", a.Key("ctrl+s")), ('key ctrl+s in "Notepad"', a.Key("ctrl+s", window="Notepad")),
    ("scroll down 5", a.Scroll("down", 5)), ('scroll up until "Row 60"', a.Scroll("up", until="Row 60")), ("scroll down 3 at 12", a.Scroll("down", 3, 12)),
    ("open spotify", a.OpenApp("spotify")), ('open "Visual Studio Code"', a.OpenApp("Visual Studio Code")), ("open visual studio code", a.OpenApp("visual studio code")),
    ("go youtube.com", a.OpenUrl("https://youtube.com")), ("go spotify:search:daft punk", a.OpenUrl("spotify:search:daft%20punk")), ("go ms-settings:bluetooth", a.OpenUrl("ms-settings:bluetooth")),
    ("set volume 30", a.Set("volume", "30")), ("set volume +10%", a.Set("volume", "+10")), ('set volume 20 "Spotify"', a.Set("volume", "20", "Spotify")), ("set volume mute", a.Set("volume", "mute")),
    ("set mute on", a.Set("volume", "mute")), ("set brightness 70  # nice", a.Set("brightness", "70")), ("set dark off", a.Set("dark", "off")), ('set clipboard "a\\tb"', a.Set("clipboard", "a\tb")),
    ("set dance on", a.Set("dance", "on")), ("set dance stop", a.Set("dance", "off")), ("set power shutdown", a.Set("power", "off")), ('set wallpaper "pictures/cat.jpg"', a.Set("wallpaper", "pictures/cat.jpg")),
    ('window left "Spotify"', a.Arrange("left", "Spotify")), ("window maximize", a.Arrange("max")), ("window left spotify", a.Arrange("left", "spotify")),
    ('file write "desktop/todo.txt" "milk\\neggs"', a.File("write", "desktop/todo.txt", "milk\neggs")), ('file write "desktop/todo" "x"', a.File("write", "desktop/todo.txt", "x")),
    ('file read "C:\\new\\table.txt"', a.File("read", "C:\\new\\table.txt")), ('file move "downloads/*.png" "pictures/new"', a.File("move", "downloads/*.png", "pictures/new")),
    ('file find "invoice"', a.File("find", "invoice")), ("file list downloads", a.File("list", "downloads")), ('file delete "desktop/x.txt"', a.File("trash", "desktop/x.txt")),
    ('run "Get-Volume C"', a.Run("Get-Volume C")), ('run Get-Item "C:\\new" | Select-Object Name', a.Run('Get-Item "C:\\new" | Select-Object Name')), ('run "echo \\"hi\\""', a.Run('echo "hi"')),
    ("wait 3", a.Wait(3)), ("wait 3s", a.Wait(3)), ("wait", a.Wait(2)), ("read", a.Read()), ("read 2", a.Read(2)), ("look", a.Look()),
    ('at 640 360 "play"', a.ClickAt(500, 500, "play")), ('at 640 360 "play" double', a.ClickAt(500, 500, "play", "double")), ('drag 0 0 1280 720 "slider"', a.Drag(0, 0, 1000, 1000, "slider")),
    ('note "x"', a.Note("x")), ('ask "Which one?"', a.Ask("Which one?")), ("ask Which one?", a.Ask("Which one?")), ('done "All done."', a.Done("All done.")), ("done", a.Done()), ('fail "No."', a.GiveUp("No.")), ("ignore", a.Ignore()), ("ignore not for me", a.Ignore())])
def test_every_command(line, action):
    assert meant(line) == action


@pytest.mark.parametrize("line", ["click", "click save", "click 99", "type", 'type 12 "x"', "key", "key hyper+x", "at 5 5", 'at 5000 5 "x"', "drag 1 2 3", "set", "set volume 130", "set volume loud", "set gamma 3",
                                  "set power explode", "window", "window sideways", "file", "file eat x", 'file move "a"', 'file write "desktop/x.docx" "hi"', "run", "open", "ask", "fly 3", '"hello"', "click 12 now", 'done "x" y "z'])
def test_nonsense_says_what_is_wrong(line):
    with pytest.raises(a.Invalid) as problem:
        meant(line)
    assert len(str(problem.value)) > 10


LONG = '''# opening it first
open notepad

- type "Dear Ann,\\nit's \\"done\\" # really" in "Notepad"
2. key ctrl+s
```
done "Saved."
'''


@pytest.mark.parametrize("piece", [0, 1, 3, 7])
def test_an_answer_in_pieces_is_the_same_answer(piece):
    found = commands(LONG, piece)
    assert [c.verb for c in found] == ["open", "type", "key", "done"] and found[0].thought == "opening it first"
    assert found[1].words[0].text == 'Dear Ann,\nit\'s "done" # really'


def test_a_line_counts_only_once_it_is_complete():
    lines = Lines()
    lines.feed("set volume 3")
    assert lines.next() is None                                 # 3 or 30?
    lines.feed('0\ntype "a\n')
    assert lines.next().line == "set volume 30" and lines.next() is None        # a quote may go on for several lines
    lines.feed('b"\n')
    assert lines.next().words[0].text == "a\nb"
