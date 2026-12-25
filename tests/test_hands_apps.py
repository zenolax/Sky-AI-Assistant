"""Matching the names people use to apps and windows."""
import pytest

from sky.contracts import DesktopError, Rect, Window
from sky.hands.apps import App, belongs_to, choose, is_web, pick_window, safe_link, safe_url, wants_new

NAMES = """Google Chrome|Chrome Remote Desktop|Calculator|Visual Studio Code|Visual Studio 2022|Unity Hub|Notepad|Notepad++
Paint|Paint 3D|File Explorer|Settings|Microsoft Edge|Firefox|Steam|SteamVR|Discord|Uninstall Discord|Spotify|Word|WordPad
Excel|Apple Music|YouTube Music|Command Prompt|Windows PowerShell|OBS Studio|Epic Games Launcher|Microsoft Teams|Terminal
Adobe Photoshop 2025|OneNote|Blender 4.2|Rocket League®|Pokémon Showdown|7-Zip File Manager""".replace("\n", "|").split("|")
APPS = [App(name, "x") for name in NAMES]


def window(title, app="x.exe", kind="", handle=1):
    return Window(handle, title, app, Rect(0, 0, 9, 9), kind)


@pytest.mark.parametrize("said, name", [
    ("chrome", "Google Chrome"), ("Google Chrome", "Google Chrome"), ("calc", "Calculator"), ("vs code", "Visual Studio Code"),
    ("VSCode", "Visual Studio Code"), ("visual studio", "Visual Studio 2022"), ("unity", "Unity Hub"), ("notepad", "Notepad"),
    ("notepad++", "Notepad++"), ("paint", "Paint"), ("explorer", "File Explorer"), ("file explorer", "File Explorer"),
    ("the settings app", "Settings"), ("edge browser", "Microsoft Edge"), ("steam", "Steam"), ("discord", "Discord"),
    ("spotfy", "Spotify"), ("microsoft word", "Word"), ("cmd", "Command Prompt"), ("powershell", "Windows PowerShell"),
    ("obs", "OBS Studio"), ("photoshop", "Adobe Photoshop 2025"), ("one note", "OneNote"), ("epic games", "Epic Games Launcher"),
    ("blender", "Blender 4.2"), ("rocket league", "Rocket League®"), ("pokemon showdown", "Pokémon Showdown"),
    ("7zip", "7-Zip File Manager"), ("uninstall discord", "Uninstall Discord"), ("teams", "Microsoft Teams")])
def test_apps_by_the_names_people_use(said, name):
    assert choose(said, APPS).name == name


@pytest.mark.parametrize("said", ["minecraft", "task manager", "photos", "bank", "word perfect", "discord bot", "x", "???"])
def test_no_wild_guesses(said):
    with pytest.raises(DesktopError, match=r"No app called .* is installed.*\.$"):
        choose(said, APPS)


def test_close_ones_are_named_and_two_equals_are_a_question():
    with pytest.raises(DesktopError, match='"Discord"'):
        choose("discord canary", APPS)
    with pytest.raises(DesktopError, match='"Apple Music" or "YouTube Music"|"YouTube Music" or "Apple Music"'):
        choose("music", APPS)
    versions = [App("Unity 2021.3.1f1", "a"), App("Unity 2022.3.5f1", "b")]
    assert choose("unity", versions).name.startswith("Unity 202")


def test_windows_in_other_languages():
    german = [App("Rechner", "x", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"), App("Editor", "x", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
              App("Word", "x", r"{6D809377-6AF0-444B-8957-A3773F02200E}\Microsoft Office\root\Office16\WINWORD.EXE")]
    assert choose("calculator", german).name == "Rechner" and choose("notepad", german).name == "Editor"
    with pytest.raises(DesktopError):
        choose("office", german)


def test_asking_for_a_new_one():
    assert wants_new("a new notepad window") == (True, "notepad") and wants_new("new Chrome") == (True, "Chrome")
    assert wants_new("notepad (new window)") == (True, "notepad") and wants_new("another terminal") == (True, "terminal")
    assert wants_new("chrome in a new window") == (True, "chrome") and wants_new("New York Times"[4:]) == (False, "York Times")
    assert wants_new("Notepad") == (False, "Notepad")


def test_which_window_belongs_to_an_app():
    chrome = App("Google Chrome", "x", "Chrome")
    assert belongs_to(chrome, window("How to use Notepad - Google Chrome", "chrome.exe"))
    assert not belongs_to(App("Notepad", "x"), window("How to use Notepad - Google Chrome", "chrome.exe"))
    assert belongs_to(App("Notepad", "x"), window("*todo.txt - Notepad", "notepad.exe"))
    assert not belongs_to(App("Notepad", "x"), window("a.txt - Notepad++", "notepad++.exe"))
    assert belongs_to(App("Microsoft Edge", "x"), window("News - Microsoft Edge", "msedge.exe"))
    assert belongs_to(App("File Explorer", "x"), window("Downloads", "explorer.exe", "CabinetWClass"))
    assert not belongs_to(App("File Explorer", "x"), window("Run", "explorer.exe", "#32770"))
    assert belongs_to(App("Settings", "x"), window("Settings", "systemsettings.exe"))
    assert belongs_to(App("Unity 2022.3.5f1", "x"), window("Game - Main - Windows - Unity 2022.3.5f1 <DX11>", "unity.exe"))
    assert not belongs_to(App("Unity Hub", "x"), window("Game - Main - Windows - Unity 2022.3.5f1 <DX11>", "unity.exe"))
    assert belongs_to(App("7-Zip File Manager", "x", r"{6D80}\7-Zip\7zFM.exe"), window("C:\\stuff", "7zfm.exe"))


def test_unity_means_the_editor_when_that_is_open(monkeypatch):
    from sky.control import Control
    from sky.hands import apps
    editor = window("Game - Main - Windows - Unity 2022.3.5f1 <DX11>", "unity.exe", handle=7)
    shown, opened = [], [editor]
    monkeypatch.setattr(apps.windows, "visible_windows", lambda minimised=False: opened)
    monkeypatch.setattr(apps.windows, "focus", lambda handle: shown.append(handle) or True)
    mine = apps.Apps(Control())
    mine._apps, mine._read_at = APPS, 1e12
    mine._start = lambda app, before: f"started {app.name}"
    assert mine.open("Unity") == editor.title and shown == [7]
    assert mine.open("a new unity window") == "started Unity Hub"
    opened.clear()
    assert mine.open("unity") == "started Unity Hub" and mine.open("spotify") == "started Spotify"
    opened.append(window("Song - Artist", "spotify.exe", handle=9))
    assert mine.open("spotify") == "Spotify" and shown == [7, 9]


def test_switching_by_title_or_program():
    windows = [window("Inbox (3) - Bob - Outlook", "olk.exe", handle=1), window("#general | Server - Discord", "discord.exe", handle=2),
               window("main.py - proj - Visual Studio Code", "code.exe", handle=3), window("Song - Artist", "spotify.exe", handle=4),
               window("Untitled - Notepad", "notepad.exe", handle=5), window("notes.txt - Notepad", "notepad.exe", handle=6),
               window("Downloads", "explorer.exe", "CabinetWClass", handle=7)]
    pick = lambda said: (pick_window(said, windows) or window("", handle=0)).handle
    assert pick("Discord") == 2 and pick("vs code") == 3 and pick("spotify") == 4 and pick("outlook") == 1
    assert pick("notepad") == 5 and pick("notes.txt - Notepad") == 6 and pick("Inbox (4) - Bob - Outlook") == 1
    assert pick("file explorer") == 7 and pick("downloads") == 7 and pick("minecraft") == 0 and pick("") == 0 and pick("x") == 0


@pytest.mark.parametrize("url, want", [
    ("https://example.com/a?b=c&d=e#f", "https://example.com/a?b=c&d=e#f"), ("youtube.com", "https://youtube.com"),
    ("HTTP://A.b/", "http://A.b/"), ("http://localhost:8000/x", "http://localhost:8000/x"),
    ("https://a.b/x y\"z", "https://a.b/x%20y%22z"), ("https://a.b/%20", "https://a.b/%20"), ("https://bücher.de/ä", "https://xn--bcher-kva.de/%C3%A4")])
def test_web_addresses(url, want):
    assert safe_url(url) == want


@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///C:/x.exe", "ms-settings:", "C:\\x.exe", "\\\\server\\x", "", "https://",
                                 "https://a b.com", "data:text/html,hi", "http://a:99999/", "--flag", "steam://run/1"])
def test_nothing_but_web_pages(url):
    with pytest.raises(DesktopError, match="is not a web address"):
        safe_url(url)


@pytest.mark.parametrize("link, want", [("spotify:search:daft punk", "spotify:search:daft%20punk"), ("STEAM://rungameid/730", "steam://rungameid/730"), ("ms-settings:", "ms-settings:"),
                                        ('x-test:a" --evil "b', "x-test:a%22%20--evil%20%22b"), ("mailto:a@b.c?subject=Hé", "mailto:a@b.c?subject=H%C3%A9"), ("a.b:x\n\u202ey", "a.b:xy")])
def test_links_into_programs(link, want):
    assert safe_link(link) == want and not is_web(link)


@pytest.mark.parametrize("link", ["file:///C:/Windows/System32/calc.exe", "javascript:alert(1)", "FILE:x", "shell:startup", "nothing", ":x", "1x:y", "a b:c", "search-ms:x", "x:" + "a" * 5000])
def test_links_that_stay_shut(link):
    with pytest.raises(DesktopError):
        safe_link(link)


def test_what_is_a_web_page():
    assert all(map(is_web, ("https://x.com", "youtube.com", "youtube.com:443/x", "localhost:3000", "HTTP://X.COM")))
    assert not any(map(is_web, ("spotify:x", "file:///x", "ms-settings:display", "com.epicgames.launcher://x")))
