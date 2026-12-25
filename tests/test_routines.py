"""One phrase for several things."""
import pytest

from sky import routines
from sky.routines import Routine, Wish, find, split, understand


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr("sky.config.HOME", tmp_path / "data")
    return tmp_path / "data"


@pytest.mark.parametrize("text, steps", [
    ("open Discord, open Steam, volume 40", ("open Discord", "open Steam", "volume 40")), ("open Discord and Steam", ("open Discord", "open Steam")),
    ("open Discord, Steam and Spotify, then set the volume to 40.", ("open Discord", "open Steam", "open Spotify", "set the volume to 40")),
    ("pause the music and lock the PC", ("pause the music", "lock the PC")), ("play Simon and Garfunkel", ("play Simon and Garfunkel",)),
    ("open Outlook and then check whether Nora has written, and tell me", ("open Outlook", "check whether Nora has written", "tell me")),
    ("text Nora hi, how are you; open Spotify", ("text Nora hi, how are you", "open Spotify")), ("", ()), (" , ; ", ())])
def test_the_steps(text, steps):
    assert split(text) == steps


def test_a_plain_file(home):
    home.mkdir()
    (home / "routines.txt").write_bytes("\ufeffgame time: open Discord, open Steam\r\n- good night: lock the PC\r\nno colon here\r\n: nothing\r\nempty:\r\n".encode())
    assert routines.every() == [Routine("game time", ("open Discord", "open Steam")), Routine("good night", ("lock the PC",))]
    assert len(routines.lines()) == 5, "what makes no sense stays there, for whoever wrote it"


@pytest.mark.parametrize("said, phrase", [("game time", "game time"), ("Gametime!", "game time"), ("It's game time.", "game time"), ("start the game time routine please", "game time"), ("let's do game time now", "game time"),
                                          ("Good night", "good night"), ("game", ""), ("what time is the game", ""), ("", ""), ("routine", ""), ("it's my", "")])
def test_calling_one(said, phrase):
    routines.write(["game time: open Discord", "good night: lock the PC"])
    assert (find(said) or Routine("", ())).phrase == phrase


@pytest.mark.parametrize("said, wish", [
    ("When I say game time, open Discord and Steam.", Wish("add", "game time", ("open Discord", "open Steam"))),
    ("When I say “game time”, open Discord, open Steam and set the volume to 40.", Wish("add", "game time", ("open Discord", "open Steam", "set the volume to 40"))),
    ("whenever I say good night please pause the music and lock the PC", Wish("add", "good night", ("pause the music", "lock the PC"))),
    ("If I say \"focus\" then I want you to close Discord", Wish("add", "focus", ("close Discord",))),
    ("Make a routine called work: open Outlook, then go to example.com", Wish("add", "work", ("open Outlook", "go to example.com"))),
    ("delete the game time routine", Wish("drop", "game time")), ("Forget the routine called work.", Wish("drop", "work")), ("what are my routines?", Wish("list")), ("What routines do I have", Wish("list")),
    ("when I say Nora I mean starfish on Discord", None), ("when I say hello she never answers", None), ("what is my routine for the gym", None), ("open the routine folder", None), ("if I say yes", None), ("", None)])
def test_making_one(said, wish):
    assert understand(said) == wish


def carried(said):
    return routines.carry_out(understand(said))


def test_what_comes_of_it():
    assert carried("what are my routines") == "You have none yet. Tell me one, like “when I say game time, open Discord and Steam”."
    assert carried("when I say game time, open Discord and Steam") == "Okay. When you say “game time”, I'll open Discord and open Steam."
    assert carried("when I say good night, lock the PC") == "Okay. When you say “good night”, I'll lock the PC."
    assert carried("when I say gametime, open Steam") and [each.steps for each in routines.every()] == [("lock the PC",), ("open Steam",)], "the new one wins"
    assert carried("what are my routines") == "You have 2: “good night” and “gametime”."
    assert carried("forget the game time routine") == "I forgot “gametime”." and carried("delete the lunch routine") == "There's no routine called “lunch”."
    assert carried("when I say log in, type my password is hunter2").startswith("I don't keep passwords")
    assert routines.lines() == ["good night: lock the PC"]
    routines.write([f"thing {chr(97 + n // 26)}{chr(97 + n % 26)}: open Paint" for n in range(200)])
    assert len(routines.lines()) == routines.MOST and carried("when I say lunch, lock the PC").startswith("I know 60 routines")


@pytest.mark.parametrize("said, phrase", [("When I say let's go, open Discord", "let's go"), ("when I say stop everything, pause the music", "stop everything"), ("create a routine called let's go: open Steam", "let's go"),
                                          ("when I say goodnight lock the pc", "goodnight"), ("whenever I say “go home”, close Slack", "go home")])
def test_a_phrase_with_a_verb_in_it(said, phrase):
    assert understand(said).phrase == phrase
