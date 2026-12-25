"""How much of the user's Claude plan gets used: a few numbers per day in data/usage.json, nothing about what was asked.

A plan has two limits, one for five hours and one for a week, and Claude Code tells how full they are with everything the user does.
Which part of that is ours has to be worked out. Between two looks, a limit can't have risen less than what we took from it in the
meantime, so every stretch says how much a wish can have cost at most, and the quietest one says it best. Everything is put in terms of
what Claude Code says an answer would cost at API prices, because a big model takes more from a plan than a small one.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

from . import config, store

log = logging.getLogger("sky.usage")
DAYS = 60
LIMITS = ("five_hour", "seven_day")
LAG = 90                    # seconds after which an answer has surely arrived in the limits
LOOKS, OLD = 150, 14 * 86400        # how many looks at the limits are kept, and for how long
_lock = threading.Lock()    # the bills come in on another thread than the wishes


# --- taking it down ---

def paid(tokens: int, cost: float, at: float | None = None) -> None:
    """One answer of Claude: how many tokens were new, and what they would cost at API prices. Never raises: a number less is
    no reason to break anything."""
    now = at or time.time()
    with _lock:
        days = _days()
        day = _day(days, date.fromtimestamp(now))
        day["tokens"] += tokens
        if cost > 0:
            day["priced"] += tokens
            day["cost"] = round(day["cost"] + cost, 7)
        _keep("usage.json", dict(sorted(days.items())[-DAYS:]))
        plan = _plan()
        plan["cost"] = round(plan["cost"] + max(cost, 0), 7)
        plan["fresh"] = [bill for bill in plan["fresh"] if now - bill[0] < LAG] + [[now, max(cost, 0)]]
        _keep("plan.json", plan)


def wish(free: bool, today: date | None = None) -> None:
    """One finished wish. Free: it took no thinking."""
    with _lock:
        days = _days()
        day = _day(days, today or date.today())
        day["wishes"] += 1
        day["free"] += free
        _keep("usage.json", dict(sorted(days.items())[-DAYS:]))


def saw(limits: dict[str, tuple[float, float]], step: float = 0, at: float | None = None) -> None:
    """How full the limits are: percent, and when they start over. step is how finely that was told, 0.1 or 1 percent;
    without it, it's too rough or too old to work anything out with."""
    now = at or time.time()
    with _lock:
        plan = _plan()
        plan["now"] = {name: list(limits[name]) for name in LIMITS if name in limits}
        if step and all(name in limits for name in LIMITS):
            settled = plan["cost"] - sum(cost for when, cost in plan["fresh"] if now - when < LAG)
            plan["looks"] = [look for look in plan["looks"] if now - look[0] < OLD][1 - LOOKS:] + [
                [now, plan["cost"], round(settled, 7), step, *limits[LIMITS[0]], *limits[LIMITS[1]]]]
        _keep("plan.json", plan)


# --- telling it ---

def summary(today: date | None = None) -> str:
    """Today and the last seven days in two short sentences."""
    now, days, looks = today or date.today(), _days(), _plan()["looks"]
    week = [_day(days, now - timedelta(days=n)) for n in range(7)]
    wishes, free, tokens = (sum(day[name] for day in week) for name in ("wishes", "free", "tokens"))
    if not wishes:
        return "Nothing yet this week."
    known = sum(day["priced"] for day in days.values())
    price = sum(day["cost"] for day in days.values()) / known if known else 0       # for days from before it was written down
    costs = [day["cost"] + (day["tokens"] - day["priced"]) * price for day in week]
    first = f"Today {short(week[0]['tokens'])} tokens{_share(costs[0], looks, 0)}. " if week[0]["wishes"] else ""
    gratis = f", {free} of them free" if free else ""
    comma = "," if (part := _share(sum(costs), looks, 1)) else ""
    return f"{first}Last 7 days {short(tokens)} tokens{part}{comma} for {wishes} wish{'es' * (wishes != 1)}{gratis}."


def limits(at: float | None = None) -> dict[str, tuple[float, datetime | None]]:
    """How full the plan's limits are by all we know, and when they start over. Empty when nobody has ever said."""
    now, found = at or time.time(), {}
    for name, (used, resets) in _plan()["now"].items():
        found[name] = (used, datetime.fromtimestamp(resets)) if resets > now else (0.0, None)
    return found


def short(tokens: int) -> str:
    """850, 1.4k, 23k"""
    return str(tokens) if tokens < 1000 else f"{round(tokens / 1000, 1 if tokens < 9950 else None):g}k"


def _share(cost: float, looks: list[list[float]], which: int) -> str:
    """", at most 0.4% of a 5-hour limit". Until that's known, what it would cost without a plan."""
    if cost <= 0:
        return ""
    most = cost * _rate(looks, which)
    if most <= 25:
        number = math.ceil(most * 10 - 1e-9) / 10 if most < 5 else math.ceil(most - 1e-9)
        return f", at most {number:g}% of {('a 5-hour limit', 'a week')[which]}"
    return f", about ${cost:.2f} at API prices" if cost >= .005 else ", less than a cent at API prices"


def _rate(looks: list[list[float]], which: int) -> float:
    """How many percent of a limit a dollar's worth of answers takes at most."""
    best, used, resets = math.inf, 4 + 2 * which, 5 + 2 * which
    for n, before in enumerate(looks):
        for after in looks[n + 1:]:
            took = after[2] - before[1]             # only what has surely arrived, and surely wasn't there before
            same = abs(after[resets] - before[resets]) < 120 or not before[resets] and after[0] - before[0] < 5 * 3600     # 0: not begun yet
            if took > 0 and same:
                rise = max(after[used] - before[used], 0) + max(before[3], after[3])        # both numbers are rounded
                best = min(best, rise / took)
    return best


# --- the files ---

def _day(days: dict[str, dict[str, Any]], which: date) -> dict[str, Any]:
    return days.setdefault(str(which), {"wishes": 0, "free": 0, "tokens": 0, "priced": 0, "cost": 0.0})


def _days() -> dict[str, dict[str, Any]]:
    try:
        raw = _load("usage.json")
        return {str(day): {name: kind(what.get(name, 0)) for name, kind in (("wishes", int), ("free", int), ("tokens", int), ("priced", int), ("cost", float))}
                for day, what in raw.items()}
    except (ValueError, AttributeError, TypeError):
        return {}


def _plan() -> dict[str, Any]:
    try:
        raw = _load("plan.json")
        return {"cost": float(raw.get("cost", 0)), "fresh": [[float(n) for n in bill] for bill in raw.get("fresh", []) if len(bill) == 2],
                "now": {name: (float(raw["now"][name][0]), float(raw["now"][name][1])) for name in LIMITS if name in raw.get("now", {})},
                "looks": [[float(n) for n in look] for look in raw.get("looks", []) if len(look) == 8]}
    except (ValueError, AttributeError, TypeError, KeyError, IndexError):
        return {"cost": 0.0, "fresh": [], "now": {}, "looks": []}


def _load(name: str) -> dict[str, Any]:
    try:
        return json.loads((config.HOME / name).read_text("utf-8"))
    except OSError:
        return {}


def _keep(name: str, what: dict[str, Any]) -> None:
    try:
        store.write(config.HOME / name, json.dumps(what))
    except OSError as error:
        log.info("couldn't write down the usage: %s", type(error).__name__)
