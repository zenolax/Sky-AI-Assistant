"""What the user has told us to keep in mind: who people are, what they call things, how they like it done.

It is a plain text file with one thing per line, so everybody can read, change and delete it. It stays on this PC, except
that the brain gets to read it with every task. What goes in comes from the user; plain code checks that, because a web
page would like to be remembered, too.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from . import config, store

MOST, LONGEST = 100, 240        # things, and characters in one

# Words that say how things hang together. Whoever writes a sentence down may add these without the user having said them.
_GLUE = set("""a about account after all also always an and any app are as ask asks at be because before belongs by call called calls can chat contact contacts do does done
    first follow for friend friends from full goes group has have he her hers him his i if in instead into is it its just keep kept known like likes main make
    me mean means message messages more my name named names never nickname not of on one only open opens or our out own person phrase play prefer prefers program put
    refer refers remember remembers reply request says say saying screen send sends server she should so some start stands takes tell text that the their them then there these they thing
    things this those to under use used user username users uses want wants was we website were what whatever when whenever where which who whose will with word
    words you your yours""".split())
_SECRET = re.compile(r"""\b(?:pass\s?(?:word|code|phrase|wd)|pin(?:\s(?:code|number))?|cvv|cvc|(?:security|recovery|backup|2fa|login)\scodes?|(?:seed|recovery)\sphrase
    |(?:api|private|secret)\skey)\b (?:\s(?:for|to|of|on|at)\s[^.:=]{1,30}?)? (?: \s(?:is|are|equals)\b | \s?[:=] ) \s*(?!in\b|on\b|at\b|saved\b|stored\b|kept\b|my\b|the\b|not\b|a\b)\S+
    | \b(?:pin|passcode|cvv|cvc)\s\#?\d{3,8}\b | \bpass(?:word|wd)\s(?=\S*\d)\S{5,}
    | \bpassport\s(?:(?:number|no\.?|nr\.?|\#)\s?)?(?:is\s|:\s?)?(?=\S*\d)[a-z0-9]{6,12}\b""", re.I | re.X)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")
_lock = threading.RLock()


def _file() -> Path:
    return config.HOME / "memory.txt"


def lines() -> list[str]:
    """Everything, oldest first."""
    try:
        return _lines()
    except OSError:
        return []


def _lines() -> list[str]:
    """The same for whoever wants to change something. If the file can't be read right now, it isn't empty."""
    return [line for line in map(tidy, store.read(_file()).splitlines()) if line][:MOST]


def tidy(line: str) -> str:
    """One line, without control characters or a dash in front."""
    line = " ".join("".join(c if c.isprintable() else " " for c in line).split())
    return re.sub(r"^[-*•]\s+", "", line)[:LONGEST].strip()


def write(things: list[str]) -> None:
    """Take this instead of everything there was."""
    kept = list(dict.fromkeys(filter(None, map(tidy, things))))[:MOST]
    with _lock:
        store.write(_file(), "".join(f"{line}\n" for line in kept))


def add(thing: str) -> str:
    """Keep one more thing. Says why not, or ""."""
    thing = tidy(thing)
    with _lock:
        known = _lines()
        if _same(thing) in map(_same, known):
            return ""
        if len(known) >= MOST:
            return f"My memory is full ({MOST} things). Something has to go first, in Settings under Memory."
        write([*known, thing])
    return ""


def matching(words: str) -> list[str]:
    """The lines that have all of these words in them."""
    wanted = re.findall(r"\w+", words.casefold())
    return [line for line in lines() if wanted and set(wanted) <= set(re.findall(r"\w+", line.casefold()))]


def drop(things: list[str]) -> None:
    with _lock:
        write([line for line in _lines() if line not in things])


def refusal(thing: str) -> str:
    """Why this is never kept, or ""."""
    from .brain.numbers import card_in, ssn_in
    if _SECRET.search(thing):
        return "I don't keep passwords, PINs or codes. A password manager is the place for those."
    if card_in(thing) or ssn_in(thing, "") or any(sum(c.isdigit() for c in found) >= 10 for found in _IBAN.findall(thing)):
        return "That looks like a bank account, a payment card or a social security number, and I never keep those."
    return ""


def is_theirs(thing: str, said: str) -> bool:
    """Whether this is what the user said, in other words perhaps. Names, numbers and addresses have to come from them, and
    most of the rest; otherwise it may be something a web page came up with."""
    heard = {_stem(word) for word in re.findall(r"\w+", said.casefold())}
    content = [word for word in re.findall(r"\w+", thing) if len(word) > 1 or word.isdigit()]
    content = [(n, word) for n, word in enumerate(content) if word.casefold() not in _GLUE]
    new = [(n, word) for n, word in content if _stem(word.casefold()) not in heard]
    if any(n and word[0].isupper() or any(c.isdigit() for c in word) for n, word in new) or re.search(r"\w@\w|://", thing) and new:
        return False
    return len(new) <= max(1, len(content) // 3)


def means_something(wish: str) -> bool:
    """Whether the user has given a meaning of their own to words in this wish, like "work mode"."""
    said = f" {_same(wish)} "
    for line in lines():
        phrases = re.findall(r"[\"“”]([^\"“”]{2,60})[\"“”]", line)
        if found := re.search(r"\b(?:when(?:ever)?|if) (?:i|they|the user) says? (.{2,60}?)(?:,|:|\bthen\b|\bit means\b|\bthat means\b|\bmeans\b|\bopen\b|\bstart\b|\bplay\b|$)", line, re.I):
            phrases.append(found[1])
        if any(f" {_same(phrase)} " in said for phrase in phrases if _same(phrase)):
            return True
    return False


def _same(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _stem(word: str) -> str:
    """Enough of a word to recognise "friends" in "friend" and "4" in "4th"."""
    if number := re.fullmatch(r"(\d+)(?:st|nd|rd|th)", word):
        return number[1]
    return re.sub(r"(?:ing|ed|es|e|s)$", "", word) if len(word) > 4 else word
