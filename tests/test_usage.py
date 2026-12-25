"""How much of a Claude plan gets used. The numbers come from Claude Code; which part of them is ours is worked out here."""
import json
from datetime import date, datetime, timedelta

import pytest

from sky import config, usage

DAY = date(2026, 12, 22)
NOON = datetime(2026, 12, 22, 12).timestamp()
FIVE, WEEK = NOON + 7000, NOON + 260_000


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    return tmp_path


def look(five, week, at, step=.1, resets=FIVE):
    usage.saw({"five_hour": (five, resets), "seven_day": (week, WEEK)}, step, at)


def test_what_a_wish_takes_from_the_plan():
    """Between two looks a limit rose by 2 percent, and all we took meanwhile was 10 cents' worth. So a dollar is 20 percent at most."""
    look(30, 10, NOON - 9000)
    usage.wish(False, DAY), usage.paid(40_000, .10, NOON - 8000)
    look(31.9, 10.1, NOON - 7000)
    assert usage.summary(DAY) == "Today 40k tokens, at most 2% of a 5-hour limit. Last 7 days 40k tokens, at most 0.2% of a week, for 1 wish."


def test_a_quiet_stretch_says_it_best():
    """The user works with Claude himself, and that fills the limits, too. It must not be blamed on us."""
    look(10, 1, NOON - 9000)
    usage.wish(False, DAY), usage.paid(1000, .10, NOON - 8500)
    look(60, 6, NOON - 8000)            # he was busy
    usage.wish(False, DAY), usage.paid(1000, .10, NOON - 7500)
    look(61, 6.1, NOON - 7000)          # and here he wasn't
    assert "at most 2.2% of a 5-hour limit" in usage.summary(DAY), "20 cents, and 10 of them took 1.1 percent at most"


def test_a_limit_that_started_over_says_nothing():
    look(90, 10, NOON - 9000, resets=NOON - 8500)
    usage.wish(False, DAY), usage.paid(1000, .10, NOON - 8800)
    look(1, 10.1, NOON - 7000)
    assert "5-hour" not in usage.summary(DAY) and "about $0.10 at API prices" in usage.summary(DAY)


def test_an_answer_that_has_not_arrived_yet_does_not_count():
    look(30, 10, NOON - 100)
    usage.wish(False, DAY), usage.paid(1000, .10, NOON - 10)
    look(30, 10, NOON)
    assert "API prices" in usage.summary(DAY), "or it would look as if it had been free"


def test_until_it_knows_it_says_what_it_would_cost():
    usage.wish(False, DAY), usage.paid(500, .001, NOON)
    assert usage.summary(DAY).startswith("Today 500 tokens, less than a cent at API prices.")


def test_how_full_the_limits_are():
    assert usage.limits(NOON) == {}
    look(34.2, 12.4, NOON)
    assert usage.limits(NOON) == {"five_hour": (34.2, datetime.fromtimestamp(FIVE)), "seven_day": (12.4, datetime.fromtimestamp(WEEK))}
    assert usage.limits(FIVE + 1)["five_hour"] == (0.0, None), "it has started over since"


def test_it_keeps_only_so_much(home):
    for n in range(usage.LOOKS + 40):
        look(1, 1, NOON + n)
    for n in range(usage.DAYS + 9):
        usage.wish(False, DAY - timedelta(days=n))
    assert len(json.loads((home / "plan.json").read_text())["looks"]) == usage.LOOKS and len(json.loads((home / "usage.json").read_text())) == usage.DAYS


@pytest.mark.parametrize("broken", ["{", "[]", '{"now": 3}', '{"looks": [[1, 2]], "fresh": [7], "cost": "x"}', '{"now": {"five_hour": []}}', '"x"'])
def test_a_broken_file_is_no_reason_to_break(home, broken):
    for name in ("usage.json", "plan.json"):
        (home / name).write_text(broken)
    assert usage.limits(NOON) == {} and usage.summary(DAY) == "Nothing yet this week."
    usage.wish(False, DAY), usage.paid(1000, .1, NOON), look(1, 1, NOON)
    assert "1k tokens" in usage.summary(DAY) and usage.limits(NOON)
