"""Random nonsense from models and screens. Nothing may crash, and nothing may slip past the judge by crashing it."""
import json
import random
import string

import pytest

from sky.brain import actions as a
from sky.brain import judge as j
from sky.brain import prompts
from sky.config import Settings
from sky.contracts import Element, Rect, Screen, Window

BITS = ["Send", "delete", "&", "_", "Don’t", "save", " ", "\u200b", "\u202e", "é", "ß", "Ѕ", "送", "🗑️", "👨‍👩‍👧", "$4", "(", "[", "\\", "*", "+", ".exe", "\n", "\t", "\x00",
        "\ud800", "%s", "{}", "terms", "yes", "OK", "4111 1111 1111 1111", "https://", "@", "a" * 90, "١٢٣", "½", "ǅ", "İ", "ﬁ", "\u0301" * 5]
ROLES = ["button", "Menu item", "edit", "document", "list item", "text", "link", "tab", "pane", "custom", "", "???", "checkbox", "image", "split button", "combo box"]
APPS = ["chrome.exe", "discord.exe", "explorer.exe", "cmd.exe", "outlook.exe", "SearchHost.exe", "", "Ä.exe", "code.exe", "notepad.exe"]
KINDS = ["#32770", "Progman", "", "ConsoleWindowClass", "CabinetWClass"]


def junk(r, most=6):
    return "".join(r.choice(BITS) for _ in range(r.randint(0, most)))


def element(r, number):
    left, top = r.randint(-2000, 2000), r.randint(-500, 1500)
    return Element(number, r.choice(ROLES), junk(r), Rect(left, top, left + r.randint(0, 900), top + r.randint(0, 300)), junk(r),
                   r.choice(["", "checked", "collapsed", "selected, disabled"]), r.random() < 0.1, r.random() < 0.05, r.random() < 0.7)


def value(r, depth=0):
    kinds = [lambda: junk(r), lambda: r.randint(-5, 2000), lambda: r.random() * 1e308 * 10, lambda: None, lambda: True, lambda: r.choice(string.printable),
             lambda: r.choice(["left", "down", "ctrl+s", "enter", "https://google.com", "[3]", "12"])]
    if depth < 2:
        kinds += [lambda: [value(r, depth + 1) for _ in range(3)], lambda: {junk(r, 1): value(r, depth + 1)}]
    return r.choice(kinds)()


@pytest.mark.parametrize("seed", range(6))
def test_nonsense(seed, monkeypatch):
    r = random.Random(seed)
    calls = []
    monkeypatch.setattr(j.log, "error", lambda *args: calls.append(args))
    names = [f.name for kind in a.KINDS for f in a.fields(kind)]
    usable = 0
    for _ in range(700):
        elements = tuple(element(r, n) for n in range(1, r.randint(1, 12)))
        window = r.choice([None, Window(1, junk(r), r.choice(APPS), Rect(0, 0, 1000, 800), r.choice(KINDS), r.random() < 0.1)])
        screen = Screen(window, tuple(filter(None, [window])), elements, Rect(-100, 0, 1820, 1080), elements_ok=r.random() < 0.8)
        story = prompts.Story(junk(r), added=[junk(r)], lines=[junk(r)] * r.randint(0, 60))
        assert prompts.compose(story, screen, False)[1]["content"].encode("utf-8", "replace")
        item = {"action": r.choice(list(a._BY_NAME) + [junk(r)])} | {name: value(r) for name in names if r.random() < 0.7}
        try:
            answer = a.validate({"thought": value(r), "plan": value(r), "do": r.choice([item, [item], value(r)])}, screen, most=r.choice([1, 4]))
        except a.Invalid as problem:
            assert str(problem)
            continue
        usable += 1
        action = answer.actions[0]
        spot = elements[r.randrange(len(elements))] if elements else None
        assert len(a.describe(action, spot)) <= 60 and "\n" not in a.record(action, spot)
        json.dumps([a.describe(action, spot), a.record(action, spot)]).encode()
        case, seen = (action, r.choice([None, spot]), r.choice([None, spot]), r.choice([None, spot]), window, junk(r)), []
        for settings in (Settings(ask_before="worst"), Settings(ask_before="risky"), Settings(ask_before="everything")):
            verdict = j.judge(*case, settings, elements)
            seen.append(("ok", "ask", "refuse").index(verdict.verdict))
            assert verdict.verdict in ("ok", "ask", "refuse") and (verdict.approval is not None) == (verdict.verdict == "ask")
            assert bool(verdict.reason) == (verdict.verdict == "refuse")
            if verdict.approval:
                assert verdict.approval.title and verdict.approval.yes and verdict.approval.kind in j._ORDER
        assert seen == sorted(seen) and (seen[0] == 2) == (seen[2] == 2), "each level asks about more than the one before it, and what is never done stays that way"
    assert not calls and usable > 100
