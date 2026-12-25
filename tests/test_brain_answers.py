"""What models may say and what they get to read."""
import json

import pytest

from sky.brain import actions as a
from sky.brain import prompts
from sky.contracts import Element, Rect, Screen, Window

from .fakes import FakeDesktop, fake_jpeg

SCREEN = FakeDesktop(None, "notepad", "discord").look(False)


def check(do, **more):
    return a.validate({"thought": "t", "do": do}, SCREEN, **more).actions


def test_the_schema_is_strict_everywhere():
    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False and node["required"] == list(node["properties"])
            assert not {"pattern", "maxLength", "minLength", "format", "oneOf"} & set(node)
            [walk(v) for v in node.values()]
        elif isinstance(node, list):
            [walk(v) for v in node]
    full, blind, seen = a.schema(first=True), a.schema(can_see=False), a.schema(has_picture=True)
    [walk(s) for s in (full, blind, seen, a.CHECK)]
    names = lambda s: {o["properties"]["action"]["const"] for o in s["properties"]["do"]["anyOf"]}
    assert len(names(full)) == 15 and list(full["properties"]) == ["thought", "plan", "do"]
    assert names(full) - names(blind) == {"click_at", "drag", "look"} and names(full) - names(seen) == {"look"}
    assert "plan" not in blind["properties"]
    assert a.schema(most=4)["properties"]["do"]["type"] == "array"


def test_good_answers():
    assert check({"action": "click", "id": 1, "kind": "left"}) == (a.Click(1),)
    assert check({"action": "Click", "id": "[1]"}) == (a.Click(1),)                         # small slips are forgiven
    assert check({"action": "type", "id": 0, "text": "a\r\nb\x07\ud800", "enter": "true"}) == (a.Type(0, "a\nb\ufffd", False, True),)
    assert check({"action": "click_at", "x": 640, "y": 360, "label": "x"}, frame=(1280, 720)) == (a.ClickAt(500, 500, "x"),)
    assert check({"action": "scroll", "direction": "down", "amount": 99}) == (a.Scroll("down", 10, 0),)
    assert check({"action": "open_url", "url": "localhost:3000/a b"}) == (a.OpenUrl("http://localhost:3000/a%20b"),)
    assert a.validate({"action": "look"}, SCREEN).actions == (a.Look(),)
    both = check([{"action": "click", "id": 1}, {"action": "key", "keys": "Return"}], most=4)
    assert both == (a.Click(1), a.Key("enter")) and both[0].thought == "t"
    plan = a.validate({"thought": 5, "plan": ["a", "", 3, *"bcdefgh"], "do": {"action": "done"}}, SCREEN)
    assert plan.plan == tuple("abcdef") and plan.actions == (a.Done("Done."),)


@pytest.mark.parametrize("do,says", [
    (None, '"do" is missing'), ([], '"do" is missing'), ("click", '"do" is missing'), ({"action": "clik"}, 'no action "clik"'), ({}, 'no action ""'),
    ({"action": "click"}, 'also needs "id"'), ({"action": "click", "id": 57}, "There is no control 57. The list goes up to 8."),
    ({"action": "click", "id": 0}, "no control 0"), ({"action": "click", "id": True}, "must be a number"), ({"action": "click", "id": "x"}, "must be a number"),
    ({"action": "click", "id": float("nan")}, "must be a number"), ({"action": "click", "id": 10 ** 400}, "must be a number"),
    ({"action": "click", "id": 1, "kind": "middle"}, "left, double, right"), ({"action": "type", "id": 4, "text": "x"}, "is a button"),
    ({"action": "type", "id": 8, "text": ""}, "nothing to type"), ({"action": "type", "id": 8, "text": ["x"]}, "must be text"),
    ({"action": "key", "keys": "ctrl+a ctrl+c"}, "one combination"), ({"action": "click_at", "x": 1001, "y": 1, "label": "x"}, "x goes from 0 to 1000"),
    ({"action": "click_at", "x": 1, "y": 1, "label": " "}, "what is there"), ({"action": "open_url", "url": "C:\\x"}, "not a web address"),
    ({"action": "open_url", "url": "https://["}, "not a web address"), ({"action": "open_url", "url": "https://a.b:80:80"}, "not a web address"),
    ({"action": "ask", "question": "\u200b"}, "is empty"), ([{"action": "wait"}, {"action": "wait"}], "one action at a time"), ([3], "is an object")])
def test_bad_answers_say_what_to_do(do, says):
    with pytest.raises(a.Invalid, match="^.*" + says.replace(".", r"\.")):
        check(do)


def test_limits_of_pictures_and_batches():
    for do, more, says in (({"action": "click_at", "x": 1, "y": 1, "label": "x"}, {"can_see": False}, "no pictures"),
                           ({"action": "look"}, {"has_picture": True}, "already have"),
                           ({"action": "read"}, {}, "no action"),
                           ([{"action": "wait"}] * 2, {}, "Only one action")):
        with pytest.raises(a.Invalid, match=says):
            check(do, **more)
    for do, kept in (([{"action": "click", "id": 1}, {"action": "read"}], 2), ([{"action": "read"}, {"action": "click", "id": 1}], 1),
                     ([{"action": "wait"}, {"action": "done"}, {"action": "click", "id": 1}, {"action": "wait"}], 2)):
        answer = a.validate({"do": do}, SCREEN, most=4)     # what comes after something that has to be seen first is left out
        assert len(answer.actions) == kept and answer.dropped == len(do) - kept
    empty = Screen(None)
    with pytest.raises(a.Invalid, match="No controls are listed"):
        a.validate({"do": {"action": "click", "id": 1}}, empty)


def test_what_the_user_reads():
    button = Element(1, "button", "Save", Rect(0, 0, 9, 9))
    says = {a.Click(1): 'Clicking "Save"', a.Click(1, "double"): 'Double-clicking "Save"', a.Key("ctrl+s"): "Pressing Ctrl+S",
            a.OpenApp("notepad"): "Opening Notepad", a.OpenUrl("https://www.bbc.co.uk/news"): "Opening bbc.co.uk", a.Type(1, "", True): "Clearing the text",
            a.Type(1, "", False, True): "Pressing Enter", a.Scroll("down"): "Scrolling down"}
    assert {action: a.describe(action, button) for action in says} == says
    long = a.describe(a.Type(1, "hello world\n" * 50))
    assert long.startswith('Typing "hello world hello') and long.endswith('…"')
    for action in (a.Type(1, "x" * 99), a.Click(1), a.ClickAt(1, 1, "y" * 99), a.OpenApp("z" * 99), a.SwitchWindow("w" * 99), a.OpenUrl("https://" + "u" * 99)):
        assert len(a.describe(action, Element(1, "button", "n" * 100, Rect(0, 0, 1, 1)))) <= 48
    assert a.describe(a.Click(1), Element(1, "button", "", Rect(0, 0, 1, 1))) == "Clicking a button"


def window(app, title="T", kind=""):
    return Window(1, title, app, Rect(0, 0, 9, 9), kind)


def test_app_names():
    assert [a.app_name(w) for w in (None, window("chrome.exe"), window("explorer.exe"), window("explorer.exe", kind="Progman"), window("ApplicationFrameHost.exe", "Photo - Photos"))] == \
        ["the desktop", "Chrome", "File Explorer", "the desktop", "Photos"]


# --- prompts ---

def test_controls_as_text():
    monitor = Rect(-1000, 0, 0, 500)
    elements = (Element(1, "button", 'Say "hi"\nthere', Rect(-600, 200, -400, 300), state="disabled"),
                Element(2, "edit", "Name", Rect(-1000, 0, -900, 10), value="Ann\u202e\nSmith", focused=True),
                Element(3, "edit", "Password", Rect(-10, 490, 0, 500), password=True))
    text = prompts.controls(Screen(None, elements=elements, monitor=monitor))
    assert text.splitlines() == ["[1] button \"Say 'hi' there\" (500,500) disabled", '[2] edit "Name" (50,10) = "Ann Smith" focused',
                                 '[3] edit "Password" (995,990) password, only the user can fill this in']
    assert "(640,360)" in prompts.controls(Screen(None, elements=elements[:1], monitor=monitor), (1280, 720))


def test_long_lists_keep_the_boxes_some_text_and_all_ids():
    kinds = ["link"] * 300 + ["text"] * 100 + ["edit"]
    elements = tuple(Element(n, kind, f"n{n}", Rect(0, 0, 9, 9), clickable=kind != "text") for n, kind in enumerate(kinds, 1))
    lines = prompts.controls(Screen(None, elements=elements, monitor=Rect(0, 0, 100, 100))).splitlines()
    assert len(lines) == 141 and lines[-1] == "(261 more left out)" and '[401] edit "n401"' in lines[-2]
    assert sum("text" in line for line in lines) >= 30


def test_the_story_only_grows():
    story, before = prompts.Story("do it", past=(("earlier", "done: ok"),)), ""
    for n in range(80):
        story.add(f"step {n}", keep=n == 3)
        text = prompts._background(story)
        grew = text.startswith(before)
        assert grew or (n + 1 - 25) % 10 == 0                                       # only a fold may change what came before
        before = text
    assert "(50 earlier steps not shown)\n4. step 3\n51. step 50" in text and text.endswith("80. step 79")


def test_the_order_for_a_model_that_forgets():
    story = prompts.Story("write a poem", past=(("open notepad", "done: open"),), plan=("one", "two"))
    story.add("click x: the screen changed")
    story.hear("make it short")
    system, user = prompts.compose(story, SCREEN, False)
    text = user["content"]
    order = ["EARLIER TASKS", "TASK: write a poem", "newest wins: make it short", "PLAN: 1. one 2. two", "STEPS SO FAR", "1. click x", "THE SCREEN NOW", "App: Notepad",
             "Other windows", "CONTROLS", "[1] menu item", "LAST RESULT: THE USER SAYS NOW"]
    assert [text.index(part) for part in order] == sorted(text.index(part) for part in order)
    seen = Screen(**{**vars(SCREEN), "jpeg": fake_jpeg(1280, 720)})
    assert [p["type"] for p in prompts.compose(story, seen, True)[1]["content"]] == ["text", "image_url", "text"]
    assert system["content"] == prompts.system() and "click_at" not in prompts.system(False)


def test_the_order_for_one_that_remembers():
    story = prompts.Story("write a poem", past=(("open notepad", "done: open"),))
    recap, user = prompts.tell(story, "SCREEN: x", fake_jpeg(1280, 720), fresh=True)
    assert recap == {"role": "recap", "content": ""} and user["content"][0]["type"] == "image_url"
    text = user["content"][1]["text"]
    assert text.index("open notepad") < text.index("TASK: write a poem") < text.index("SCREEN: x")
    story.told = len(story.lines)
    story.add("click x: ok")
    story.reading = "Once upon a time"
    (user,) = prompts.tell(story, "SCREEN: y", None, fresh=False)
    assert "write a poem" not in user["content"] and "- click x: ok" in user["content"] and "Once upon a time" in user["content"]
    recap, user = prompts.tell(story, "SCREEN: y", None, fresh=True)            # starting over: everything once more
    assert "TASK: write a poem" in user["content"] and "1. click x: ok" in user["content"]
    (user,) = prompts.tell(prompts.Story("and again"), "SCREEN: y", None, fresh=False)
    assert user["content"].startswith("NEW TASK FROM THE USER: and again")


def test_when_there_is_nothing_to_list():
    blank = Screen(None, monitor=Rect(0, 0, 100, 100), elements_ok=False)
    assert "Use look to get a picture" in prompts.compose(prompts.Story("x"), blank, False)[1]["content"]
    assert "Use keys, open_app" in prompts.compose(prompts.Story("x"), blank, False, can_see=False)[1]["content"]
    admin = Screen(Window(1, "Reg", "regedit.exe", Rect(0, 0, 9, 9), elevated=True), monitor=Rect(0, 0, 100, 100))
    assert "administrator" in prompts.compose(prompts.Story("x"), admin, False)[1]["content"]


def test_picture_sizes():
    assert prompts.picture_size(fake_jpeg(1280, 533), Rect(0, 0, 3440, 1440), 1280) == (1280, 533)
    for broken in (None, b"", b"\xff\xd8", b"\xff\xd8\xff\xe0\x00\x02", b"junk" * 9):
        assert prompts.picture_size(broken, Rect(0, 0, 2560, 1440), 1280) == (1280, 720)
    assert prompts.picture_size(None, Rect(0, 0, 1024, 768), 1280) == (1024, 768)


def test_reading_json_out_of_anything():
    assert a.find_object('{"x": 1} {"do": 2}') == {"do": 2} and a.find_object('{"x": 1}') == {"x": 1}
    assert a.find_object(json.dumps({"do": {"action": "type", "text": "{\"do\": 1}"}}))["do"]["action"] == "type"
    assert a.find_object("no") is None and a.find_object("[" * 100_000 + "{") is None
