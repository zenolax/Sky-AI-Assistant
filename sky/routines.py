"""Routines: one phrase that stands for several things, like "game time" for Discord, Steam and a little more volume.

They are in a plain text file, one on each line: the phrase, a colon, and the steps with commas in between. Steps that need no
thinking happen at once, and the brain gets the rest. All of it is in the user's own words, and only they can write in there.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import NamedTuple

from . import config, store
from .memory import refusal

MOST, LONGEST, STEPS = 60, 600, 12      # routines, characters in one, and steps
_lock = threading.RLock()

# What a step begins with. "Open Discord, Steam and Spotify" are three of them.
_OPENS = r"(?:open|start|launch|close|quit)"
_BEGINS = (rf"(?:{_OPENS}|play|pause|resume|stop|skip|next|set|turn|switch|mute|unmute|put|make|move|snap|show|hide|minimi[sz]e|maximi[sz]e|go|visit|search|google|look|check|find|tell|read|say|type|write|send|text"
           r"|message|e?mail|call|join|remind|wake|lock|sleep|shut|restart|take|run|create|add|clear|copy|save|dance|give|bring|change|dim|enable|disable|connect|download|print|what|who|how|is|louder|quieter|volume"
           r"|brightness|dark|light|full|timer|a timer|see|watch|listen|wait|warn|pick|choose|order|translate|summari[sz]e|explain|count|help|let|keep|get|fetch|sort|rename|scroll|click|press|drag|select|ask|answer|reply"
           r"|post|share|upload|install|update|scan|record|use|fill|if|when|then)\b")
_NO_NAME = re.compile(r"\b(?:whether|if|to|for|with|about|is|are|has|have|me|it|there|new|any)\b", re.I)


class Routine(NamedTuple):
    phrase: str
    steps: tuple[str, ...]


def _file() -> Path:
    return config.HOME / "routines.txt"


def lines() -> list[str]:
    """As they stand in the file."""
    try:
        return _lines()
    except OSError:
        return []


def _lines() -> list[str]:
    """The same for whoever wants to change something. If the file can't be read right now, it isn't empty."""
    return [line for line in map(_tidy, store.read(_file()).splitlines()) if line][:MOST]


def write(them: list[str]) -> None:
    """Take these lines instead of everything there was."""
    with _lock:
        store.write(_file(), "".join(f"{line}\n" for line in list(filter(None, map(_tidy, them)))[:MOST]))


def _tidy(line: str) -> str:
    line = " ".join("".join(c if c.isprintable() else " " for c in line).split())
    return re.sub(r"^[-*•]\s+", "", line)[:LONGEST].strip()


def every() -> list[Routine]:
    """All that make sense."""
    found = []
    for line in lines():
        phrase, colon, rest = line.partition(":")
        phrase, steps = phrase.strip(" \"“”'"), split(rest)
        if colon and _key(phrase) and steps:
            found.append(Routine(phrase, steps))
    return found


def split(text: str) -> tuple[str, ...]:
    """The steps in a sentence: "open Discord and Steam, then set the volume to 40"."""
    text = text.strip(" .")
    if ";" in text:                                             # whoever writes it like that knows where they end
        return tuple(filter(None, (step.strip(" .,") for step in text.split(";"))))[:STEPS]
    parts = re.split(rf"\s*,\s*(?:and\s+)?(?:then\s+)?(?:also\s+)?|\s+(?:and\s+)?then\s+|\s+and\s+(?:also\s+)?(?={_BEGINS})", text, flags=re.I)
    steps: list[str] = []
    for part in filter(None, (part.strip(" .") for part in parts)):
        verb = re.match(rf"{_OPENS}\b", steps[-1], re.I) if steps else None
        if verb and len(part.split()) <= 4 and not re.match(_BEGINS, part, re.I) and not _NO_NAME.search(part):
            part = f"{verb[0].lower()} {part}"
        both = re.fullmatch(rf"({_OPENS})\s+([\w.+-]+(?:\s[\w.+-]+)?)((?:\s+and\s+[\w.+-]+(?:\s[\w.+-]+)?)+)", part, re.I)
        steps += [f"{both[1]} {name.strip()}" for name in re.split(r"\s+and\s+", f"{both[2]}{both[3]}")] if both else [part]
    return tuple(steps[:STEPS])


def _key(phrase: str) -> str:
    """What a phrase comes down to: "it's game time" and "Gametime!" are the same."""
    plain = " ".join(re.findall(r"[\w']+", phrase.casefold().replace("’", "'")))
    plain = re.sub(r"^(?:(?:okay|ok|please|now|hey|sky|and|it's|it is|let's|let us|run|start|do|activate|begin|launch|the|my)\s+)+", "", plain)
    plain = re.sub(r"(?:\s+(?:routine|now|please))+$", "", plain)
    return re.sub(r"[\s']", "", plain)


def find(said: str) -> Routine | None:
    """The routine that somebody calls by its phrase."""
    key = _key(said) if len(said) <= 80 else ""
    return next((each for each in every() if _key(each.phrase) == key), None) if len(key) > 1 else None


class Wish(NamedTuple):
    how: str                    # "add", "drop" or "list"
    phrase: str = ""
    steps: tuple[str, ...] = ()


def understand(said: str) -> Wish | None:
    """ "When I say game time, open Discord and Steam." None for anything else."""
    text = re.sub(r"^(?:(?:okay|ok|please|hey|and|so|from now on|remember(?: that)?),?\s+)+", "", " ".join(said.split()).strip(" ."), flags=re.I)
    quoted = r"[\"“'‘](?P<quoted>[^\"“”]{2,50}?),?[\"”'’],?"
    bare = r"(?P<bare>[^,:\"“”]{2,50}?)" + (r"[,:]" if re.match(r"[^\"“”]*? (?:say|routine\b.*?) [^,:\"“”]{2,50}?[,:]", text, re.I) else "")       # a comma says where the phrase ends
    then = r"(?:\s*(?:then|please|you should|you|i want you to|i'd like you to|it means|that means|do))*"
    rest = rf"(?:{quoted}|{bare}){then} (?P<steps>{_BEGINS}.*)"
    found = (re.fullmatch(rf"(?:when(?:ever)?|if|every time|each time) i say {rest}", text, re.I)
             or re.fullmatch(rf"(?:make|create|add|set up|new)(?: me)?(?: a| another)?(?: new)? routine(?: called| named| for| with the name)? {rest}", text, re.I))
    if found:
        phrase, steps = (found["quoted"] or found["bare"]).strip(" ,.:"), split(found["steps"])
        return Wish("add", phrase, steps) if _key(phrase) and steps else None
    if found := re.fullmatch(r"(?:delete|remove|forget|cancel|drop|get rid of)(?: the| my| that)? (?:routine (?:called |named |for )?(.+)|(.+?) routine)", text, re.I):
        return Wish("drop", (found[1] or found[2]).strip(" \"“”"))
    if re.fullmatch(r"(?:what(?:'s| is| are)?|which|show(?: me)?|list|tell me)(?: all)?(?: of)?(?: the| my)? routines?(?: (?:do i have|have i got|are there|do you know))?\??", text, re.I):
        return Wish("list")
    return None


def carry_out(wish: Wish) -> str:
    """Do it, and say so."""
    with _lock:
        known = every()
        if wish.how == "add":
            there = _lines()
            same = [n for n, line in enumerate(there) if _key(line.partition(":")[0]) == _key(wish.phrase)]
            if len(known) >= MOST and not same:
                return f"I know {MOST} routines, and that's all I can keep. One of them has to go first."
            if no := refusal(" ".join(wish.steps)):
                return no
            apart = "; " if any("," in step for step in wish.steps) else ", "
            write([*(line for n, line in enumerate(there) if n not in same), f"{wish.phrase}: {apart.join(wish.steps)}"])
            return f"Okay. When you say “{wish.phrase}”, I'll {_listed(wish.steps)}."
        if wish.how == "drop":
            gone = [each for each in known if _key(each.phrase) == _key(wish.phrase)]
            if not gone:
                return f"There's no routine called “{wish.phrase}”."
            write([line for line in _lines() if _key(line.partition(":")[0]) != _key(wish.phrase)])
            return f"I forgot “{gone[0].phrase}”."
        if not known:
            return "You have none yet. Tell me one, like “when I say game time, open Discord and Steam”."
        return f"You have {len(known)}: " + _listed([f"“{each.phrase}”" for each in known]) + "."


def _listed(them) -> str:
    them = [each[:1].lower() + each[1:] if each[:1].isalpha() else each for each in them]
    return ", ".join(them[:-1]) + (" and " if len(them) > 1 else "") + them[-1]
