"""Dictation: what somebody says is typed where the cursor is, until they say that's it.

Writer knows what the spoken words mean: "comma", "new line", "scratch that". Dictation listens and types, on a thread of its own.
Reading aloud is here, too, which is the same thing the other way round.
"""
from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from typing import Any

from .contracts import DesktopError, Interrupted, Stopped
from .voice import address, tongues

log = logging.getLogger("sky.dictation")
SILENCE = 60                # seconds without a word after which nobody is dictating any more

_END = r"(?:(?:stop|end|finish|quit) (?:the )?(?:dictation|dictating|typing|writing)|(?:i'?m |i am )?(?:done|finished) (?:dictating|typing|writing))"
_BYE = rf"(?:{_END}|(?:okay |ok |and )?(?:that'?s|that is|that'?ll be|that will be) (?:it|all)(?: for now| thanks| thank you)?|(?:i'?m |i am )done|stop(?: listening)?)"
_SEND = r"(?:(?:press|hit) (?:enter|return)|send (?:it|that|the message)|send)"
_UNDO = r"(?:scratch|strike|delete|undo|erase|remove) (?:that|it|the last (?:part|sentence|bit|one))|undo"
_NAMED = r"(?:a|an|the|another|every|each|my|your|our|his|her|their|its|same|long|short|whole|brand|trial|missing|extra)"
# "The waiting period" and "colon cancer" have nothing to do with marks.
_PERIODS = (r"(?:time|trial|grace|waiting|notice|break|class|free|lunch|first|second|third|fourth|fifth|last|next|final|early|late|test|testing|cooling|cooling[ -]off|incubation|probation(?:ary)?|transition(?:al)?|historical"
            r"|menstrual|extended|limited|entire|pay|billing|holding|recovery|any|some|one|two|three|\d+|month|week|day|hour|year|minute|\w+[ -]\w+[ -]long|heavy|missed|rental|reporting|growth|warranty|rest|exam|holiday)")
_COLONS = r"(?:cancer|surgery|cleans\w*|polyps?|exam\w*|screenings?|health|infections?|hydrotherapy|biopsy|cells?|issues?|problems?)"
_EMOJI = {"smiley": "🙂", "smiling": "🙂", "smile": "🙂", "happy": "😄", "laughing": "😂", "crying laughing": "😂", "sad": "🙁", "crying": "😢", "heart": "❤️", "thumbs up": "👍", "thumbs down": "👎",
          "fire": "🔥", "wink": "😉", "winking": "😉", "party": "🎉", "skull": "💀", "eyes": "👀", "clap": "👏", "clapping": "👏", "thinking": "🤔", "cool": "😎", "rocket": "🚀", "check mark": "✅",
          "ok": "👌", "wave": "👋", "waving": "👋", "hundred": "💯", "angry": "😠", "love": "😍", "kiss": "😘", "poop": "💩", "star": "⭐", "sun": "☀️", "shrug": "🤷", "pray": "🙏", "praying": "🙏", "facepalm": "🤦"}
_MARKS = {"comma": ",", "full stop": ".", "period": ".", "question mark": "?", "exclamation mark": "!", "exclamation point": "!", "colon": ":", "semicolon": ";", "semi colon": ";", "ellipsis": "…", "dot dot dot": "…"}
_LETTER = r"(?:dear|hi|hello|hey|good (?:morning|afternoon|evening)|best|kind regards|best regards|regards|sincerely|yours|cheers|thanks|thank you|love)"
_SMALL = set("and but or so then the a an to of in on at with for because which that who if when while as is are was were it this these he she they we you my your his her our their not also just from by like than".split())


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s']+", " ", text.lower().replace("’", "'")).split())


def starts(text: str) -> bool:
    """Whether somebody wants to dictate."""
    plain = re.sub(r"^(?:(?:okay|ok|please|now|and|hey|(?:can|could|will) you|let'?s|let me|i want to|i'?d like to|i would like to)\s+)+|\s+(?:please|now|for me|here)$", "", _plain(text))
    return bool(re.fullmatch(r"(?:(?:take|start|begin|turn on|open|do)(?: a| some| the)? dictation|(?:start |begin )?dictat(?:e|ing)(?: something| a message| a text| this)?|dictation(?: mode)?|voice typing"
                             r"|(?:type|write)(?: down)? (?:what|whatever|everything|as) i(?:'m| am)? (?:say(?:ing)?|talk(?:ing)?|speak(?:ing)?|dictate)|start (?:voice )?typing(?: what i say)?)", plain))


def reads(text: str) -> str:
    """What somebody wants to hear read out: "selection", "page", "clipboard", or "" for something else."""
    plain = re.sub(r"^(?:(?:okay|ok|please|now|and|hey|(?:can|could|will|would) you)\s+)+|\s+(?:please|now|for me)$", "", _plain(text))
    aloud = r"(?: to me| out loud| aloud| out)*"
    if re.fullmatch(rf"read(?: me)?(?: out)? (?:my clipboard|the clipboard|what i(?:'ve| have)?(?: just)? copied|what'?s on (?:my|the) clipboard){aloud}", plain):
        return "clipboard"
    if re.fullmatch(rf"read(?: me)?(?: out)? (?:this|that|the|all of this|the whole)(?: whole| entire)? (?:page|article|document|story|post|e?mail|website|site|chapter|text file|pdf){aloud}", plain):
        return "page"
    if re.fullmatch(rf"read(?: me)?(?: out)? (?:this|that|it|the selection|(?:the |this |my )?(?:selected|highlighted|marked) (?:text|part|bit|passage|paragraph)|what i(?:'ve| have)? (?:selected|highlighted|marked)"
                    rf"|(?:this|that) (?:text|part|bit|passage|paragraph|message)){aloud}", plain):
        return "selection"
    return ""


def prose(text: str) -> str:
    """What is worth reading out of all the text on a page: whole sentences, and not the menus around them."""
    kept = []
    for line in text.splitlines():
        line = " ".join(line.split())
        words = len(line.split())
        if words >= 12 or words >= 5 and re.search(r"[.!?:…][\"”’')]*$", line):
            kept.append(line)
    return "\n".join(kept) or " ".join(text.split())


def joined(before: str, text: str) -> str:
    """The text, with a space in front if it needs one, and in small letters if it only goes on with a sentence."""
    if not before or not text or before[-1] in "\n\t":
        return text
    first, last = re.match(r"\w+(?:'\w+)?", text), before.rstrip()[-1:]
    if first and last not in ".!?:…\"”" and first[0].lower() in _SMALL:
        text = text[0].lower() + text[1:]
    glued = before[-1].isspace() or before[-1] in "([{“‘/\\@#-" or text[0] in ",.;:!?)]}…”’\n"
    return text if glued else f" {text}"


class Writer:
    """What somebody says, as things to do: ("type", words), ("line", "") for a line break, ("enter", ""), ("undo", "") and ("end", "")."""

    def take(self, heard: str) -> list[tuple[str, str]]:
        plain = _plain(heard)
        for what, words in (("end", _BYE), ("undo", _UNDO), ("enter", _SEND)):
            if re.fullmatch(words, plain):
                return [(what, "")]
        last = None                                             # "...see you tomorrow. Press Enter."
        for what, words in (("end", _END), ("enter", r"(?:press|hit) (?:enter|return)")):
            if found := re.search(rf"(?<=[.!?,;])\s+{words}\W*$", heard, re.I):
                heard, last = heard[:found.start()].rstrip(" ,;"), (what, "")
                break
        steps: list[tuple[str, str]] = []
        for n, line in enumerate(self._lines(self._marks(heard))):
            steps += ([("line", "")] if n else []) + ([("type", line)] if line else [])
        return steps + ([last] if last else [])

    @staticmethod
    def _marks(text: str) -> str:
        """ "Hello comma Nora" is "Hello, Nora", and "a comma" is still a comma."""
        def named(before: str) -> bool:
            return bool(re.search(rf"\b{_NAMED}\s*$", before, re.I))

        def mark(found: re.Match) -> str:
            before, after = text[:found.start()], text[found.end():]
            name = found[1].lower()
            if named(before) or not before.strip() and after.strip(" ,.") or name in ("period", "full stop") and after and not re.match(r"\s*(?:[A-Z]|new (?:line|paragraph))", after):
                return found[0]
            if name == "period" and re.search(rf"\b{_PERIODS}\s*$", before, re.I) or name == "colon" and re.match(rf"\s*{_COLONS}\b", after, re.I):
                return found[0]
            return _MARKS[name]

        text = re.sub(r"[\s,.?!]*\b(" + "|".join(sorted(_MARKS, key=len, reverse=True)) + r")\b[,.?!]*", mark, text, flags=re.I)
        text = re.sub(r"[,.]?\s*\b(" + "|".join(sorted(_EMOJI, key=len, reverse=True)) + r")(?: face)? emoji\b[.,]?", lambda found: " " + _EMOJI[found[1].lower()], text, flags=re.I)
        text = re.sub(r"[\s,]*\b(?:open|begin) (?:quotes?|quotation marks?)\b[,.]?\s*", " “", text, flags=re.I)
        text = re.sub(r"[\s,]*\b(?:close|end) (?:quotes?|quotation marks?)\b[,]?", "”", text, flags=re.I)
        return text.strip()

    @staticmethod
    def _lines(text: str) -> list[str]:
        """Cut at "new line" and "new paragraph", but not in "a new line of shoes"."""
        lines, start = [], 0
        for found in re.finditer(r"[\s,]*\b(?:new|next) (line|paragraph)\b[\s,.;:]*", text, re.I):
            before, after = text[start:found.start()], text[found.end():]
            if re.search(rf"\b{_NAMED}\s*$", before, re.I) or re.match(r"(?:of|in|for|is|was|that|which|from|to|has|with|items?|breaks?)\b", after):
                continue
            greeting = "," if re.fullmatch(rf"\W*{_LETTER}\b.{{0,30}}", before, re.I) and re.match(r"\s*,", found[0]) else ""
            lines += [before + greeting, *([""] if found[1].lower() == "paragraph" else [])]
            start = found.end()
        lines.append(text[start:])
        return [line.strip()[:1].upper() + line.strip()[1:] if n else line.strip() for n, line in enumerate(lines)]


class Dictation:
    """From the moment it is made until stop(), or until they say so. on_words gets what was typed last, on_end why it's over ("" for
    a good reason) and what they want from us instead, if that ended it. All of it on a thread of its own."""

    def __init__(self, ears: Any, desktop: Any, control: Any, on_level: Callable[[float], None], on_words: Callable[[str], None],
                 on_end: Callable[[str, str], None], since: int | None = None, first: Callable[[], Any] = lambda: None) -> None:
        self._ears, self._desktop, self._control, self._since, self._first = ears, desktop, control, since, first
        self._on_level, self._on_words, self._on_end = on_level, on_words, on_end
        self._over, self._enough = threading.Event(), threading.Event()
        self.text = ""                      # everything that was typed
        self._pieces: list[str] = []        # the same, one after the other, for "scratch that"
        threading.Thread(target=self._run, name="dictation", daemon=True).start()

    def finish(self) -> None:
        """What they are saying right now still counts."""
        self._enough.set()

    def stop(self) -> None:
        self._over.set()

    def _run(self) -> None:
        why, wish, writer = "", "", Writer()
        self._control.begin()
        try:
            self._first()                       # give the keyboard back, for one
            self._desktop.ready_to_write()
            for heard in self._ears.on_and_on(self._on_level, self._over, self._enough, SILENCE, self._since):
                heard = tongues.english(heard, getattr(self._ears, "language", "en"), writing=True)
                wish = address.words_for_us(heard) or ""
                if wish and re.fullmatch(_BYE, _plain(wish)):
                    wish = ""
                    break
                if wish and not any(what != "type" for what, _ in writer.take(wish)):
                    break                       # "Sky, what's 15% of 80?" has nothing to do with the text
                if not all([self._do(what, words) for what, words in writer.take(wish or heard)]):
                    wish = ""
                    break
                wish = ""
        except (Interrupted, Stopped):
            pass
        except Exception as problem:            # EarsError and DesktopError carry a sentence for the user
            told = isinstance(problem, DesktopError) or type(problem).__name__ == "EarsError"
            told or log.exception("dictation failed")
            why = str(problem) if told else "Something went wrong inside me."
        finally:
            self._control.end()
        log.info("dictation is over after %d characters", len(self.text))
        self._on_end(why, wish)

    def _do(self, what: str, words: str) -> bool:
        """One step. False when that was the last one."""
        if what == "type":
            if words in _MARKS.values() and self.text[-1:] in tuple(".,!?") and self._desktop.take_back(self.text[-1]):
                self.text = self.text[:-1]      # the full stop was a guess, and now they say what it is
            try:
                typed = self._desktop.dictate(words, self.text[-1:])
            except DesktopError:
                self.text += joined(self.text, words)       # so that they can copy it, at least
                raise
        elif what == "undo":
            self._undo()
            return True
        elif what in ("line", "enter"):
            self._desktop.end_line(what == "enter")
            typed = "\n"
        else:
            return False
        self._pieces.append(typed)
        self.text += typed
        if what == "type":
            self._on_words(typed.strip())
        return True

    def _undo(self) -> None:
        """Take back the last piece, unless somebody has moved the cursor since."""
        last = self._pieces.pop() if self._pieces else ""
        if last and self._desktop.take_back(last):
            self.text = self.text[:-len(last)]
            self._on_words("Took that back")
        elif last:
            self._on_words("Something has changed there, so that one is yours to delete")
