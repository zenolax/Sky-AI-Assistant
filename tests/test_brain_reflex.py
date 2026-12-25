"""What happens without any thinking, and above all what doesn't."""
from datetime import datetime

import pytest

from sky.brain.reflex import asks, reflex

APPS = {"spotify": "Spotify", "discord": "Discord", "visual studio code": "Visual Studio Code", "paint": "Paint", "steam": "Steam",
        "youtube music": "YouTube Music"}


def did(said):
    answer = reflex(said, lambda name: APPS.get(name.lower(), ""), datetime(2026, 12, 22, 15, 5))
    if answer is None:
        return None
    assert answer.sure and answer.actions[-1].action == "done"
    return [next(value for name, value in vars(a).items() if name != "thought") for a in answer.actions]


@pytest.mark.parametrize("said, first", [
    ("open spotify", "Spotify"), ("Open Spotify.", "Spotify"), ("hey sky, can you please open Discord for me?", "Discord"),
    ("launch the paint app", "Paint"), ("switch to steam", "Steam"), ("start visual studio code", "Visual Studio Code"),
    ("go to youtube", "https://youtube.com"), ("open youtube.com", "https://youtube.com"), ("open reddit.com/r/unity3d", "https://reddit.com/r/unity3d"),
    ("open youtube music", "YouTube Music"), ("take me to my gmail", "https://mail.google.com"),
    ("google how to make pasta", "https://www.google.com/search?q=how+to+make+pasta"),
    ("search youtube for lofi beats", "https://www.youtube.com/results?search_query=lofi+beats"),
    ("search for a used 3080 on ebay", "https://www.ebay.com/sch/i.html?_nkw=a+used+3080"),
    ("pause", "music"), ("pause the music please", "music"), ("play", "playpause"), ("resume the video", "playpause"), ("next song", "nexttrack"), ("skip this song", "nexttrack"),
    ("turn it up", "volumeup"), ("volume down", "volumedown"), ("minimize everything", "win+d"),
    ("open my downloads", "open"), ("show me the documents folder", "open"), ("open bluetooth settings", "ms-settings:bluetooth"),
    ("open the sound settings", "ms-settings:sound"),
    ("take a screenshot", "win+printscreen"),
    ("what time is it?", "It's 3:05 PM."), ("what's the date", "It's Tuesday, December 22, 2026."),
    ("what's 1234 times 56", "That's 69,104."), ("15% of 80", "That's 12."), ("12*7", "That's 84."), ("what is 10 / 4?", "That's 2.5."),
    ("square root of 144", "That's 12."), ("7 squared", "That's 49."), ("1,200 + 34", "That's 1,234."), ("what is 2^10", "That's 1,024."),
    ("(3 + 4) x 5", "That's 35."), ("1/3", None)])
def test_plain_wishes(said, first):
    found = did(said)
    assert (found and found[0]) == first
    assert len(found or ()) == (0 if first is None else 6 if first in ("volumeup", "volumedown") else 1 if first.startswith(("It's", "That's")) else 2)


@pytest.mark.parametrize("said, what", [
    ("mute", "volume mute "), ("unmute the sound", "volume unmute "), ("mute discord", "volume mute Discord"), ("volume 30", "volume 30 "),
    ("set the volume to 30%", "volume 30 "), ("volume to 30 percent", "volume 30 "), ("turn the volume up to 50", "volume 50 "),
    ("turn the volume up by 10", "volume +10 "), ("turn the volume down 15", "volume -15 "), ("turn down the volume to 5", "volume 5 "),
    ("set spotify's volume to 20", "volume 20 Spotify"), ("set the volume of spotify to 20", "volume 20 Spotify"), ("spotify volume 20", "volume 20 Spotify"),
    ("brightness 70", "brightness 70 "), ("set my screen brightness to 40%", "brightness 40 "), ("dim the screen", "brightness -20 "),
    ("dark mode", "dark on "), ("turn on dark mode", "dark on "), ("turn dark mode off", None), ("turn off dark mode", "dark off "), ("switch to light mode", "dark off "),
    ("dark mode off", "dark off "), ("lock my pc", "power lock "), ("volume 130", None), ("set the volume by 10", None), ("mute my ex", None), ("volume of a sphere with radius 3", None),
    ("snap this to the left", "window left "), ("move it to the other screen", "window other "), ("put this window in the middle", None),
    ("maximize this", "window max "), ("minimize this window", "window min "), ("close this window", "window close ")])
def test_settings_and_windows_happen_at_once(said, what):
    answer = reflex(said, lambda name: APPS.get(name.lower(), ""))
    found = None
    if answer:
        first, last = answer.actions
        assert answer.sure and first.direct and last.action == "done"
        found = f"{first.what} {first.to} {first.which}" if first.action == "set" else f"window {first.how} {first.title}"
    assert found == what


@pytest.mark.parametrize("said", [
    "open spotify and play some jazz", "open discord then tell bob hi", "open the file I downloaded yesterday", "open my email",
    "open the settings of discord", "open a new tab", "open it", "open", "start the washing machine", "run the numbers for me",
    "google maps", "youtube music", "search youtube for cats and play the first one", "search my mail for the invoice",
    "play some jazz", "play bohemian rhapsody", "pause my subscription", "next week I have an exam", "skip breakfast",
    "stop", "stopwatch" , "mute bob in discord", "what's 9 to 5", "call 555-1234", "2026-12-22", "555-1234", "1.2.3", "10/0", "9**9**9",
    "what is love", "what time is it in tokyo", "what's the weather", "what day is christmas", "delete everything", "is 5 * 5 more than 20",
    "go to sleep", "go to the second page", "close this", "close it", "open my music", "open discord settings", "open the volume mixer", "write 5 + 5 in notepad", ""])
def test_everything_else_is_for_the_brain(said):
    if said == "stop":
        assert did(said) == ["music", "There you go."]      # with a task running, "stop" never gets here
    else:
        assert did(said) is None


@pytest.mark.parametrize("said, does", [("unpause spotify", "playpause"), ("resume spotify", "playpause"), ("pause spotify", "music"), ("unpause", "playpause"), ("unpause the music", "playpause"),
                                        ("unpause minecraft", None), ("resume my work", None)])
def test_music_goes_on_without_a_thought(said, does):
    found = did(said)
    assert (found and found[0]) == does


@pytest.mark.parametrize("said, question", [
    ("What's the newest version of Claude Haiku?", True), ("how old is the earth", True), ("Can you tell me who won?", True), ("read me that mail", True), ("look up the weather", True), ("is my PC up to date", True),
    ("the earth is how old?", True), ("do the dishes", False), ("do I have any mail", True), ("have you seen my file", True), ("have spotify play jazz", False), ("unpause spotify", False), ("Can you pause it?", False), ("open discord", False), ("could you open spotify please", False), ("turn it up", False), ("", False)])
def test_a_question_wants_an_answer(said, question):
    assert asks(said) == question
