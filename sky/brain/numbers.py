"""What both halves of the judge need: text the way it is shown in a question, and numbers that are nobody's business."""
from __future__ import annotations

import re
import unicodedata


def shown(text: str, room: int = 600) -> str:
    """Text the way it goes into an approval: nothing invisible, nothing left out without saying so."""
    text = "".join("[tab]" if c == "\t" else c if c == "\n" or unicodedata.category(c)[0] != "C"
                   or c == "\u200d" and n and not text[n - 1].isascii() else f"[U+{ord(c):04X}]" for n, c in enumerate(text))
    if len(text) <= room:
        return text
    return f"{text[:room - 150]}\n[… and {len(text) - room:,} more characters …]\n{text[-150:]}"


def digits(text: str) -> str:
    """Plain digits and dashes, however they were written."""
    text = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else "-" if unicodedata.category(c) == "Pd" or c == "−" else c
                   for c in text)


def card_in(text: str) -> bool:
    """13 to 19 digits that add up the way every payment card does, in one piece or in groups."""
    for run in re.finditer(r"\d(?:[ \-]{0,2}\d){12,}", digits(text)):
        groups = re.findall(r"\d+", run[0])
        for start in range(len(groups)):
            number = ""
            for group in groups[start:]:
                number += group
                if len(number) > 19:
                    break
                if (len(number) >= 13 and len(set(number)) > 1 and adds_up(number)
                        and (number == group or re.match("[3-6]|2[2-7]", number))):
                    return True
    return False


def adds_up(number: str) -> bool:
    total = 0
    for place, digit in enumerate(map(int, reversed(number))):
        total += digit if place % 2 == 0 else digit * 2 - 9 * (digit > 4)
    return total % 10 == 0


def ssn_in(text: str, labels: str) -> bool:
    text = digits(text)
    if re.search(r"(?<![\d-])(?!000|666)\d{3}([- ])(?!00)\d\d\1(?!0000)\d{4}(?![\d-])", text):
        return True
    return bool(re.search(r"(?<!\d)\d{9}(?!\d)", text)
                and re.search(r"\bssn\b|social security", f"{text} {labels}", re.I))
