"""Timers, alarms and reminders: what people say about time, and what is due when.

They are kept in data/reminders.json, so they survive a restart, and what comes due while the PC is off is told afterwards. Nothing in here
thinks, asks a model or shows anything; app.py rings the bell.
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from . import clock, config, store

log = logging.getLogger("sky.reminders")
MOST = 200
LONGEST = 366 * 86400       # seconds ahead
NOT_WRITTEN = " But I can't write it down right now, so don't close me before then. Is the disk full?"
MORNING, AFTERNOON, EVENING, NIGHT = 9, 15, 19, 21          # what these mean when nobody says when exactly
_lock = threading.RLock()
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")


@dataclass(frozen=True)
class Due:
    """One of them."""
    id: int
    kind: str               # "timer", "alarm" or "reminder"
    at: float               # seconds since 1970
    what: str = ""          # "pizza", "call mom"
    again: str = ""         # "", or when it comes back: "0,1,2,3,4@09:00" for weekdays at nine, or "1800" for every half an hour
    made: float = 0.0       # when it was set, so a timer knows how much of it is over


# --- what is there ---

def _file() -> Path:
    return config.HOME / "reminders.json"


_known: dict[Path, list[Due]] = {}      # what is in the file, or should be
_owed: dict[Path, float] = {}           # what couldn't be written down yet, and when to try again


def pending() -> list[Due]:
    """The next one first."""
    with _lock:
        path = _file()
        try:
            if path not in _owed:
                _known[path] = [Due(int(d["id"]), str(d["kind"]), float(d["at"]), str(d["what"]), str(d["again"]), float(d["made"]))
                                for d in json.loads(store.read(path) or "[]")]
        except OSError:
            pass                    # somebody else has it open, so what we know has to do
        except (ValueError, TypeError, KeyError):
            _known[path] = []       # somebody has been writing in it
        return sorted(map(_on_the_clock, _known.get(path, [])), key=lambda due: due.at)


def _on_the_clock(due: Due) -> Due:
    """What comes back at nine does so in summer and in winter, and wherever somebody takes their computer."""
    clock_, at = due.again.partition("@")[2], datetime.fromtimestamp(due.at)
    if not clock_ or f"{at:%H:%M}" == clock_:
        return due
    hour, minute = map(int, clock_.split(":"))
    there = at.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
    return due if datetime.fromtimestamp(there.timestamp()) == at else replace(due, at=there.timestamp())      # there may be no such time today


def _write(all_of_them: list[Due]) -> None:
    """Nobody forgets a reminder because the disk is full: until it can be written down, it is kept in mind."""
    global _stamp
    path = _file()
    _known[path] = all_of_them[:MOST]
    try:
        store.write(path, json.dumps([asdict(due) for due in _known[path]], ensure_ascii=False, indent=0))
        _owed.pop(path, None)
    except OSError as error:
        log.warning("couldn't write down the reminders: %s", type(error).__name__)
        _owed[path] = time.monotonic() + 10
    _stamp += 1


_stamp = 0          # goes up with every change, so whoever shows them knows when to look again


def changes() -> int:
    if _owed and _owed.get(path := _file(), math.inf) < time.monotonic():
        with _lock:
            _write(_known[path])
    return _stamp


def add(kind: str, at: float, what: str = "", again: str = "", now: float | None = None) -> Due:
    with _lock:
        known = pending()
        due = Due(max((d.id for d in known), default=0) + 1, kind, at, what, again, now or time.time())
        _write([*known, due])
        log.info("a new %s", kind)
        return due


def drop(ids: list[int]) -> None:
    with _lock:
        _write([due for due in pending() if due.id not in ids])


def later(id: int, seconds: float) -> None:
    """Give one of them more time."""
    with _lock:
        _write([replace(due, at=due.at + seconds) if due.id == id else due for due in pending()])


def take_due(now: float | None = None) -> list[Due]:
    """Those whose time has come. They are gone after that, except for those that come back."""
    now = now or time.time()
    with _lock:
        known = pending()
        over = [due for due in known if due.at <= now]
        if over:
            _write([due for due in known if due.at > now] + [replace(due, at=_next(due, now)) for due in over if due.again])
        return over


def _next(due: Due, now: float) -> float:
    if not _on_days(due.again):
        step = max(int(due.again), 60)
        return due.at + step * (int((now - due.at) // step) + 1)
    days, _, clock_ = due.again.partition("@")
    at, wanted = datetime.fromtimestamp(due.at).replace(fold=0), {int(day) for day in days.split(",")}
    if clock_:
        at = at.replace(hour=int(clock_[:2]), minute=int(clock_[3:]))
    while at.timestamp() <= now or at.weekday() not in wanted:
        at += timedelta(days=1)
    return at.timestamp()


# --- what people say ---

_UNITS = {"s": 1, "sec": 1, "second": 1, "m": 60, "min": 60, "minute": 60, "h": 3600, "hr": 3600, "hour": 3600, "d": 86400, "day": 86400, "week": 604800}
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90}
_COUNT = {word: n for n, word in enumerate(_ONES)} | _TENS | {f"{ten}{gap}{one}": n + m for ten, n in _TENS.items() for m, one in enumerate(_ONES[:10]) if m for gap in "- "}
_NUMBER = re.compile(r"\b(" + "|".join(sorted(_COUNT, key=len, reverse=True)) + r")\b")


def _plain(text: str) -> str:
    """Lower case, with digits for numbers, and "6 pm" however it was written."""
    text = " ".join(text.lower().replace("’", "'").split()).strip(" .!?,;:")
    text = re.sub(r"\b([ap])\.? ?m\b\.?", r"\1m", text)
    text = _NUMBER.sub(lambda found: str(_COUNT[found[1]]), text)
    return re.sub(r"(\d) ?(am|pm)\b", r"\1 \2", text)


def duration(text: str) -> float | None:
    """Seconds: "10 minutes", "an hour and a half", "2h 30m", "half an hour". None for anything else."""
    text = _plain(text)
    text = re.sub(r"\b(?:a |1 )?half (?:an? )?(hour|minute|day)\b", r"0.5 \1", text)
    text = re.sub(r"\b(?:(\d) )?(?:a )?quarters? (?:of )?an? hour\b", lambda found: f"{int(found[1] or 1) * 15} minutes", text)
    text = re.sub(r"\b(\d+) and a half\b", r"\1.5", text)
    text = re.sub(r"\ba couple (?:of )?", "2 ", text)
    text = re.sub(r"\ban?\b(?= (?:hour|minute|second|day|week))", "1", text)
    text = re.sub(r"\b(\d+) (hour|minute)s? and a half\b", r"\1.5 \2", text)
    piece = r"(\d+(?:\.\d+)?)[ -]?(" + "|".join(sorted(_UNITS, key=len, reverse=True)) + r")s?"
    if not re.fullmatch(rf"{piece}(?:(?:,? and |, | )?{piece})*", text):
        return None
    total = sum(float(count) * _UNITS[unit] for count, unit in re.findall(piece, text))
    return total if 1 <= total <= LONGEST else None


class Moment(NamedTuple):
    at: datetime
    again: str = ""
    soon: bool = False          # so and so long from now, and not a time on the clock


_PARTS = {"morning": MORNING, "afternoon": AFTERNOON, "evening": EVENING, "night": NIGHT}
_CLOCK = re.compile(r"(?:at |by |around )?(?:(?P<word>noon|midday|midnight)|(?P<half>half past|quarter past|quarter to|(?P<some>\d{1,2})(?: minutes?)? (?:past|to)) (?P<of>\d{1,2})"
                    r"|(?P<hour>\d{1,2})(?:[:.](?P<minute>\d\d))?(?: o'?clock)?)(?: (?P<side>am|pm))?(?: sharp)?")


def _time(text: str) -> tuple[int, int, bool] | None:
    """Hour, minute, and whether it is clear which half of the day that is."""
    found = _CLOCK.fullmatch(text)
    if not found:
        return None
    if found["word"]:
        return None if found["side"] else (0 if found["word"] == "midnight" else 12, 0, True)
    hour, minute = int(found["of"] or found["hour"]), int(found["minute"] or 0)
    if found["some"] and int(found["some"]) % 5 and "minute" not in text:
        return None                 # "from 9 to 5"
    if found["half"]:
        some = {"half past": 30, "quarter past": 15, "quarter to": -15}.get(found["half"]) or int(found["some"]) * (-1 if found["half"].endswith("to") else 1)
        hour, minute = (hour + (some < 0) * 23) % 24 if some < 0 else hour, some % 60
    if hour > 24 or minute > 59 or found["side"] and not 1 <= hour <= 12:
        return None
    if found["side"]:
        return hour % 12 + 12 * (found["side"] == "pm"), minute, True
    return hour % 24, minute, hour > 12 or hour == 0 or bool(found["minute"]) and len(found["hour"] or "") == 2 and hour < 10


def _after(now: datetime, seconds: float) -> datetime:
    """So much later, also in the night in which the clocks change."""
    return datetime.fromtimestamp(now.timestamp() + seconds)


def moment(text: str, now: datetime | None = None, morning: bool = False) -> Moment | None:
    """When that is: "in 20 minutes", "at 6", "tomorrow at half past 8", "friday at noon", "every weekday at 9". morning: somebody wants to
    be woken, so 7 is in the morning."""
    now, text = now or datetime.now(), _plain(text)
    text = re.sub(r"^(?:on|for|at) ", "", text)
    text = re.sub(r",? (?:please|thanks|thank you)$", "", text)
    if found := re.fullmatch(r"(20\d\d)-(\d\d?)-(\d\d?)[ t](\d\d?):(\d\d)(?::\d\d)?", text):       # how a model may put it
        try:
            exact = datetime(*(int(part) for part in found.groups()))
        except ValueError:
            return None
        return Moment(exact) if now < exact < now + timedelta(seconds=LONGEST) else None
    names = "|".join(_DAYS)
    if found := re.fullmatch(rf"(.*?\S),? ((?:every|each|daily|on weekdays|on weekends|(?:from )?(?:{names}) (?:to|through|thru|till|until) (?:{names})|(?:on )?(?:{names})s)\b.*)", text) if re.match(r"\D{0,12}\d|.*(?:noon|night|morning|evening)", text) else None:      # "at 9 every weekday"
        text = f"{found[2]} {found[1]}"
    if found := re.fullmatch(r"(?:in|after) (.+)|(.+) from now", text):
        if (seconds := duration(found[1] or found[2])) is not None:
            return Moment(_after(now, seconds), soon=True)
    if found := re.fullmatch(r"(?:every|each) (?:other )?(.+)", text):
        what = found[1] if re.match(r"\d", found[1]) else f"1 {found[1]}"
        if " other " not in f" {text} " and (step := duration(what)) is not None and step < 86400:
            return Moment(_after(now, step), str(int(step)), True) if step >= 60 else None

    # Take away what says which day and which part of it. What is left has to be a time on the clock, or nothing at all.
    again, day, rest, part, said = "", None, text, "", False
    if found := re.match(r"(?:every ?day|daily|each day)\b ?|every (?=morning|afternoon|evening|night)", rest):
        again, rest = "0,1,2,3,4,5,6", rest[found.end():]
    elif found := re.match(r"(?:every (?:weekday|working day|work day|workday)|(?:on )?(?:weekdays|working days|work days|workdays))\b ?", rest):
        again, rest = "0,1,2,3,4", rest[found.end():]
    elif found := re.match(r"(?:every weekend|(?:on )?weekends)\b ?", rest):
        again, rest = "5,6", rest[found.end():]
    elif found := re.match(r"(?:every|each) ((?:" + "|".join(_DAYS) + r")(?:(?:,? and |, | )(?:" + "|".join(_DAYS) + r"))*)\b ?", rest):
        again, rest = ",".join(str(n) for n, name in enumerate(_DAYS) if name in found[1]), rest[found.end():]
    elif found := re.match(rf"(?:every |from |on )?({names}) (?:to|through|thru|till|until) ({names})\b ?", rest):
        first, last = _DAYS.index(found[1]), _DAYS.index(found[2])
        again, rest = ",".join(str((first + n) % 7) for n in range((last - first) % 7 + 1)), rest[found.end():]
    elif found := re.match(rf"(?:on )?((?:{names})s(?:(?:,? and |, )(?:{names})s)*)\b ?", rest):
        again, rest = ",".join(str(n) for n, name in enumerate(_DAYS) if name in found[1]), rest[found.end():]
    elif found := re.match(r"(?:this|the|over the) weekend\b ?", rest):
        day, rest = now.date() + timedelta(days=max(5 - now.weekday(), 0)), rest[found.end():]
    for _ in range(3):
        rest = rest.strip(" ,")
        if found := re.search(r"\b(today|tonight|tomorrow|day after tomorrow|the day after tomorrow)\b", rest) if day is None and not again else None:
            day = now.date() + timedelta(days=2 if "after" in found[1] else found[1] == "tomorrow")
            part = part or ("night" if found[1] == "tonight" else "")
            said = said or found[1] == "tonight"
        elif found := re.search(rf"\b(?:on |this |next )?({names})\b", rest) if day is None and not again else None:
            ahead = (_DAYS.index(found[1]) - now.weekday()) % 7
            day = now.date() + timedelta(days=ahead or 7 * (not re.search(r"\d|noon", rest)))
            day += timedelta(days=7 * (found[0].startswith("next") and ahead < 3 and day - now.date() < timedelta(days=3)))
        elif found := re.search(r"\b(?:on )?(?:the )?(?:(?P<month>" + "|".join(_MONTHS) + r") (?P<day>\d{1,2})(?:st|nd|rd|th)?|(?P<day2>\d{1,2})(?:st|nd|rd|th)(?: (?:of )?(?P<month2>"
                                + "|".join(_MONTHS) + r"))?)\b(?:,? (?P<year>20\d\d))?", rest) if day is None and not again else None:
            number, name = int(found["day"] or found["day2"]), found["month"] or found["month2"]
            day = _date(now, number, _MONTHS.index(name) + 1 if name else 0, int(found["year"] or 0))
            if day is None:
                return None
        elif found := re.search(r"\b(?:in the |this |at )?(morning|afternoon|evening|night)\b", rest) if not part else None:
            part = found[1]
            day = day or (now.date() if found[0].startswith("this") else None)
        else:
            break
        rest = f"{rest[:found.start()].rstrip()} {rest[found.end():].lstrip()}".strip(" ,")
    rest = re.sub(r"^(?:at|on)$", "", rest)
    if rest:
        if (at := _time(rest)) is None:
            return None
        hour, minute, clear = at
        if not clear and (part or morning and hour < 12):
            if part in ("afternoon", "evening", "night") and hour < 12 and not (part == "night" and hour < 5):
                hour += 12
            clear = True
    elif part or day or again:
        hour, minute, clear = (20 if said else _PARTS[part]) if part else MORNING, 0, True
    else:
        return None
    start = datetime.combine(day or now.date(), datetime.min.time()).replace(hour=hour, minute=minute)
    if again:
        days = {int(n) for n in again.split(",")}
        if not clear and hour < 7:                      # "every day at 6" is mostly not at dawn
            start += timedelta(hours=12)
        while start <= now or start.weekday() not in days:
            start += timedelta(days=1)
        return Moment(start, again)
    if not clear:
        halves = [start, start + timedelta(hours=12)] if hour < 12 else [start - timedelta(hours=12), start]
        if day and day != now.date():
            start = halves[1] if hour < 7 or hour == 12 else halves[0]      # "tomorrow at 3" is in the afternoon, "tomorrow at 9" is not
        else:
            early = halves[0] + timedelta(days=0 if day else 1)
            start = next((half for half in halves if half > now), halves[1] + timedelta(days=1) if not day and hour < 7 and early - now > timedelta(hours=5) else early)
    elif start <= now and (day is None or part == "night" and hour < 5):
        start += timedelta(days=1)
    return Moment(start) if now < start < now + timedelta(seconds=LONGEST) else None


def _date(now: datetime, day: int, month: int, year: int):
    for ahead in range(13):                             # the next time there is such a day
        at_month = month or (now.month - 1 + ahead) % 12 + 1
        at_year = year or now.year + ((now.month - 1 + ahead) // 12 if not month else ahead)
        try:
            found = datetime(at_year, at_month, day).date()
        except ValueError:
            if month:
                return None
            continue
        if found >= now.date() or year:
            return found
    return None


class Wish(NamedTuple):
    """What somebody wants done about time."""
    how: str                    # "timer", "alarm", "reminder", "list", "cancel" or "more"
    when: Moment | None = None
    what: str = ""
    seconds: float = 0.0


_TIMER = r"(?:count ?down|timer)"
_SET = r"(?:(?:set|start|make|create|begin|add|put|run|give me|i need|i want)(?: me| up| on)? )?(?:another |an? |the |my |new |one )*"


def understand(said: str, now: datetime | None = None) -> Wish | None:
    """A wish about time that leaves no doubt, or None."""
    now = now or datetime.now()
    keeps = " ".join(said.replace("’", "'").split()).strip(" .!?")
    keeps = re.sub(r"^(?:(?:hey|ok|okay|please|now|and|then|also),? )*(?:(?:can|could|would|will) you (?:please )?)?(?:please )?", "", keeps, flags=re.I)
    keeps = re.sub(r",? (?:please|thanks|thank you)$", "", keeps, flags=re.I)
    text = _plain(keeps)
    if not text or len(text) > 240:
        return None
    return _asking(text) or _stopping(text) or _timing(text, now) or _waking(text, now) or _reminding(keeps, now)


def _asking(text: str) -> Wish | None:
    if re.fullmatch(r"(?:how (?:much time|long|much)(?: is| do i have| have i got| have we got)?(?: still)? ?(?:left|remaining|to go)?(?: on| in| for| until)?(?: (?:the|my))?(?: (?P<a>.+?))?(?: timer)?(?: left| remaining| goes off| is (?:up|done|over)| to go)?"
                    r"|what(?:'s| is) left (?:on|of) (?:the |my )?(?:(?P<b>.+?) )?timer|(?:check|show(?: me)?|how(?:'s| is)) (?:the |my )?(?:(?P<c>.+?) )?timers?)", text) and re.search(r"left|remain|timer|to go|goes off", text):
        found = re.search(r"\b(?:the |my )?((?:(?!left\b|on\b|for\b|until\b|the\b|my\b|in\b|of\b)\w+ )+)timer", text)
        name = "" if not found else found[1].strip()
        return Wish("list", what=f"timer {'' if re.match(r'how|what|check|show', name) else name}".strip())
    if re.fullmatch(r"(?:what|which|list|show(?: me)?|tell me|read(?: me)?|do i have|are there|when(?:'s| is| are)|what(?:'s| is| are))(?: all)?(?: any)?(?: of)?(?: the| my)?(?: next| upcoming| current)?"
                    r" (?:timers?|alarms?|reminders?)(?: do i have| have i(?: got)?(?: set)?| are (?:there|set|running)| set| running| coming up)?(?: (?:for )?(?:today|now))?", text):
        return Wish("list", what=re.search(r"timer|alarm|reminder", text)[0])
    return None


def _stopping(text: str) -> Wish | None:
    if found := re.fullmatch(r"(?:cancel|stop|end|delete|remove|clear|kill|forget|get rid of|turn off|switch off|drop)(?: the| my| that| this)?(?P<all> all| every| both)?(?: of)?(?: the| my)? ?(?P<name>.*?) ?"
                             r"(?P<kind>timer|alarm|reminder)s?(?: (?:for|about|at|to|called|named|of) (?P<more>.+))?", text):
        plural = bool(re.search(r"(?:timer|alarm|reminder)s\b", text))
        name = " ".join(filter(None, (found["name"], found["more"])))
        return Wish("cancel", what=f"{'all ' if (found['all'] or plural) and not name else ''}{found['kind']} {name}".strip())
    if found := re.fullmatch(r"(?:add|give (?:it|me)|put)(?: another| an extra)? (.+?)(?: more)?(?: (?:to|on) (?:the|my) (?:(.+?) )?timer)", text) or re.fullmatch(
            r"(?:give (?:it|me) )?(?:another )?(\d+ (?:more )?(?:minutes?|mins?|hours?))(?: more)?()", text):
        seconds = duration(found[1].replace(" more", ""))
        if seconds and ("more" in text or "another" in text or "timer" in text):
            return Wish("more", what=found[2] or "", seconds=seconds)
    return None


_SPAN = r"(?:(?:an?|half|\d[\d.:]*|quarter)\b.*?(?:hours?|hrs?|minutes?|mins?|seconds?|secs?|half|\d ?[hms])|\d+ ?(?:h|m|s)\b.*?)"


def _timing(text: str, now: datetime) -> Wish | None:
    found = (re.fullmatch(rf"{_SET}(?:(?P<name>(?!\d)[\w' -]+?) )?{_TIMER}(?: (?:for|of|to|on|at))? (?P<span>{_SPAN})(?:,? (?:for|called|named|labell?ed) (?:the |my )?(?P<name2>.+))?", text)
             or re.fullmatch(rf"{_SET}(?P<span>{_SPAN})[ -]{_TIMER}(?:,? (?:for|called|named|labell?ed) (?:the |my )?(?P<name>.+))?(?P<name2>)", text)
             or re.fullmatch(rf"{_SET}(?:(?P<name>(?!\d)[\w' -]+?) )?{_TIMER} (?:for|called|named|labell?ed) (?:the |my )?(?P<name2>.+?),? (?:for|of|in) (?P<span>{_SPAN})", text)
             or re.fullmatch(rf"(?:time|count(?: ?down)?)(?: me)?(?: from)? (?P<span>{_SPAN})(?P<name>)(?P<name2>)", text))
    if not found or (seconds := duration(found["span"].replace("-", " "))) is None:
        return None
    name = (found["name2"] or found["name"] or "").strip()
    if re.fullmatch(r"(?:me|a|an|the|my|new|one|quick|another|please|kitchen)*", name):
        name = ""
    return Wish("timer", Moment(_after(now, seconds), soon=True), name, seconds)


def _waking(text: str, now: datetime) -> Wish | None:
    if found := re.fullmatch(rf"(?:{_SET}(?:(?P<early>.+?) )?alarm(?: clock)?(?: (?:for|to|at|on))?|wake me(?: up)?) (?P<when>.+)", text):
        when, name = found["when"], ""
        if (at := _either(when, now, True)) is None:
            if cut := re.fullmatch(r"(.+?),? (?:for|called|named|to) (?:the |my )?(.+)", when):
                at, name = _either(cut[1], now, True), cut[2]
                if at and not at.soon and not _whole(name):
                    return None
        if at and found["early"]:
            at = moment(f"{found['early']} {when}", now, True) or at
        return Wish("alarm", at, name) if at else None
    if found := re.fullmatch(rf"{_SET}(.+?) alarm(?: clock)?", text):
        at = _either(found[1], now, True)
        return Wish("alarm", at) if at else None
    return None


def _either(text: str, now: datetime, morning: bool = False) -> Moment | None:
    """A time, also when the "in" or the "at" is missing or stands twice."""
    return moment(text, now, morning) or moment(f"in {text}", now)


def _reminding(keeps: str, now: datetime) -> Wish | None:
    found = re.fullmatch(r"(?P<first>.*?),? ?(?:remind me|(?:set|make|create|add)(?: me| up)? (?:an? |another |new )*reminder|don'?t let me forget)\b,?(?P<then>.*)", keeps, re.I)
    if not found:
        return None
    first, then = found["first"].strip(" ,"), found["then"].strip(" ,:")
    if first:
        at = moment(first, now)
        return Wish("reminder", at, _task(then)) if at and _task(then) and (at.soon or _whole(then)) else None
    words = then.split()
    for n in range(len(words), 0, -1):                          # "remind me tomorrow at 9 to call mom"
        if (at := moment(" ".join(words[:n]), now)) and (n == len(words) or re.match(r"(?:to|that|about|of|it's|its)$", words[n].strip(",:").lower()) or words[n - 1][-1] in ",:"):
            what = " ".join(words[n:])
            if not at.soon and not at.again:                    # "tomorrow to call mom at 9"
                for m in range(1, len(words) - n):
                    if fine := moment(" ".join([*words[:n], *words[n + m:]]), now):
                        return Wish("reminder", fine, _task(" ".join(words[n:n + m]))) if _whole(" ".join(words[n:n + m])) else None
            return Wish("reminder", at, _task(what)) if at.soon or _whole(what) else None
    for n in range(1, len(words)):                              # "remind me to call mom tomorrow at 9"
        tail = _plain(" ".join(words[n:]))
        if at := None if re.match(r"\d+(?! (?:am|pm|o'?clock)\b)(?: |$)", tail) else moment(tail, now):       # "read chapter 5" is no time
            what = " ".join(words[:n])
            return Wish("reminder", at, _task(what)) if _task(what) and _whole(what) else None
    return None


_DAY_WORDS = re.compile(r"\b(?:today|tonight|tomorrow|(?:" + "|".join(_DAYS) + r")s?(?!['’]s)|weekends?|weekdays?|every|each|daily|weekly|monthly|yearly)\b", re.I)
_LOOSE_END = re.compile(r"\b(?:and|or|at|this|by|before|until|till|on|the|an?|of|from|after|around|every|next|for|in|to|with|about|between|during|except)\W*$", re.I)


def _whole(what: str) -> bool:
    """Whether a time has been taken out of a sentence in one piece. If there is half of one left in it, somebody has to think about it."""
    return not (_DAY_WORDS.search(what) or _LOOSE_END.search(what))


def _task(text: str) -> str:
    text = re.sub(r"^(?:to|that|about|of|for|it's time to)\s+", "", text.strip(" ,:."), flags=re.I).strip(" ,:.")
    return re.sub(r"\b(my|I|I'm|me)\b", lambda found: {"my": "your", "i": "you", "i'm": "you're", "me": "you"}[found[1].lower()], text)[:200]


# --- doing it, and telling about it ---

def carry_out(wish: Wish, now: float | None = None) -> str:
    """Do it, and say so."""
    now = now or time.time()
    if wish.how in ("timer", "alarm", "reminder") and wish.when:
        if len(pending()) >= MOST:
            return "I'm keeping track of too many things already. Cancel some of them first."
        again = wish.when.again
        add(wish.how, wish.when.at.timestamp(), wish.what, f"{again}@{wish.when.at:%H:%M}" if _on_days(again) else again, now)
        return confirm(wish, datetime.fromtimestamp(now)) + (NOT_WRITTEN if _file() in _owed else "")
    if wish.how == "more":
        timers = [due for due in pending() if due.kind == "timer" and (not wish.what or wish.what in due.what.lower())]
        if not timers:
            return "There's no timer to add that to."
        later(timers[0].id, wish.seconds)
        return f"Okay, {spoken(timers[0].at + wish.seconds - now)} left."
    if wish.how == "cancel":
        return _cancel(wish.what)
    return overview(wish.what, now)


def confirm(wish: Wish, now: datetime) -> str:
    at, name = wish.when, wish.what
    if wish.how == "timer":
        return f"{spoken(wish.seconds or (at.at - now).total_seconds()).capitalize()}{f' for {name}' if name else ''}, starting now."
    when = _when(at, now)
    if wish.how == "alarm":
        return f"Your alarm goes off {when}{f': {name}' if name else ''}."
    return f"I'll remind you {when}{'' if not name else f': {name}'}."


def _when(at: Moment, now: datetime) -> str:
    if at.soon and not at.again:
        return f"in {spoken(max((at.at - now).total_seconds(), 1))}"
    if at.again:
        return _often(at.again) + (f" at {clock.time_of(at.at)}" if _on_days(at.again) else "")
    day = clock.day_of(at.at.date(), now.date())
    if day in ("Today", "Tomorrow") and now.hour < 5 and at.at.hour >= 5:       # for whoever is still up, "tomorrow" may be today
        return f"{day.lower()}, {_DAYS[at.at.weekday()].capitalize()}, at {clock.time_of(at.at)}"
    return f"at {clock.time_of(at.at)}" if day == "Today" else f"{'tomorrow' if day == 'Tomorrow' else 'on ' + day} at {clock.time_of(at.at)}"


def _on_days(again: str) -> bool:
    """On these days of the week, and not every so many seconds."""
    return "," in again or "@" in again or len(again) == 1


def _often(again: str) -> str:
    if not _on_days(again):
        return f"every {spoken(int(again)).removeprefix('1 ')}"
    days = sorted(int(day) for day in again.partition("@")[0].split(","))
    known = {(0, 1, 2, 3, 4, 5, 6): "every day", (0, 1, 2, 3, 4): "every weekday", (5, 6): "every weekend"}
    return known.get(tuple(days)) or "every " + " and ".join(_DAYS[day].capitalize() for day in days)


def spoken(seconds: float) -> str:
    """ "1 hour and 5 minutes" """
    seconds = max(round(seconds), 1)
    parts = [(seconds // 86400, "day"), (seconds % 86400 // 3600, "hour"), (seconds % 3600 // 60, "minute"), (seconds % 60, "second")]
    said = [f"{count} {name}{'s' * (count != 1)}" for count, name in parts if count][:2]
    return " and ".join(said)


def short(seconds: float) -> str:
    """ "4:32", for a small space."""
    left = max(math.ceil(seconds), 0)
    return f"{left // 3600}:{left % 3600 // 60:02}:{left % 60:02}" if left >= 3600 else f"{left // 60}:{left % 60:02}"


def title(due: Due) -> str:
    """What to say when it is due."""
    if due.kind == "timer":
        return f"Time's up: {due.what}" if due.what else "Time's up"
    if due.kind == "alarm":
        return f"It's {clock.time_of(datetime.fromtimestamp(due.at))}" + (f": {due.what}" if due.what else "")
    return due.what[:1].upper() + due.what[1:] if due.what else "You asked me to remind you"


def when_is(due: Due, now: float | None = None) -> str:
    """The small print for a list: "4:32 left", or "Tomorrow at 9:00 AM"."""
    now = now or time.time()
    if due.kind == "timer":
        return f"{short(due.at - now)} left"
    when = _when(Moment(datetime.fromtimestamp(due.at), due.again), datetime.fromtimestamp(now))
    return ("Today " if when.startswith("at ") else "") + (when if when.startswith("at ") else when.removeprefix("on ")[:1].upper() + when.removeprefix("on ")[1:]) + (
        ", an alarm" if due.kind == "alarm" and due.what else "")


def line(due: Due, now: float | None = None) -> str:
    """One of them in a list."""
    now = now or time.time()
    if due.kind == "timer":
        return f"{spoken(due.at - now)} left on the {due.what + ' ' if due.what else ''}timer"
    when = _when(Moment(datetime.fromtimestamp(due.at), due.again), datetime.fromtimestamp(now))
    return f"{'alarm' if due.kind == 'alarm' else 'reminder'} {when}{f': {due.what}' if due.what else ''}"


def overview(what: str, now: float | None = None) -> str:
    kind, _, name = what.partition(" ")
    all_of_them = [due for due in pending() if due.kind == kind or not kind]
    found = [due for due in all_of_them if name in due.what.lower()] or all_of_them
    if not found:
        return {"timer": "No timer is running.", "alarm": "No alarm is set.", "reminder": "There's nothing to remind you of."}.get(kind, "Nothing is set.")
    said = [line(due, now) for due in found[:4]]
    text = ", ".join(said[:-1]) + (", and " if len(said) > 1 else "") + said[-1]
    return text[:1].upper() + text[1:] + (f", and {len(found) - 4} more." if len(found) > 4 else ".")


def _cancel(what: str) -> str:
    everything = what.startswith("all ")
    kind, _, name = what.removeprefix("all ").partition(" ")
    name = re.sub(r"^(?:to|about|for|at)\s+", "", name)
    found = [due for due in pending() if due.kind == kind]
    if not found:
        return {"timer": "No timer is running.", "alarm": "No alarm is set."}.get(kind, "There's no such reminder.")
    if name:
        at = _time(_plain(name))
        named = [due for due in found if set(re.findall(r"\w+", name)) <= set(re.findall(r"\w+", due.what.lower()))
                 or at and (lambda t: t.hour % 12 == at[0] % 12 and t.minute == at[1])(datetime.fromtimestamp(due.at))]
        if not named:
            return f"I can't find that {kind}. There's the {line(found[0])}." if kind != "timer" else f"I can't find that one. There's {line(found[0])}."
        found = named
    if len(found) > 1 and not everything:
        return f"Which one? There's {'; '.join(line(due) for due in found[:4])}."
    drop([due.id for due in found])
    return f"All {kind}s are off." if everything and len(found) > 1 else {"timer": "The timer is off.", "alarm": "The alarm is off."}.get(kind, "Okay, no reminder.")
