"""Wishes that need no thinking: "open spotify", "volume 30", "15% of 80". They happen at once and cost nothing.

Only what is plain counts. As soon as there is any doubt about what somebody means, this says nothing and the
brain gets to think about it. What comes out is an ordinary answer, so the judge looks at it like at any other.
"""
from __future__ import annotations

import ast
import math
import operator
import re
from collections.abc import Callable
from datetime import datetime
from urllib.parse import quote_plus

from .. import clock
from .actions import Action, Answer, Arrange, Done, File, Forget, Key, OpenApp, OpenUrl, Remember, Set

_POLITE = r"^(?:(?:hey|hi|ok|okay),? )?(?:sky,? )?(?:(?:can|could|would|will) you )?(?:please )?(?:just )?"
_SITES = {
    "youtube": "youtube.com", "gmail": "mail.google.com", "google": "google.com", "google maps": "google.com/maps",
    "google docs": "docs.google.com", "google drive": "drive.google.com", "google calendar": "calendar.google.com",
    "reddit": "reddit.com", "twitter": "x.com", "facebook": "facebook.com", "instagram": "instagram.com", "tiktok": "tiktok.com",
    "netflix": "netflix.com", "twitch": "twitch.tv", "amazon": "amazon.com", "ebay": "ebay.com", "github": "github.com",
    "wikipedia": "wikipedia.org", "chatgpt": "chatgpt.com", "linkedin": "linkedin.com", "pinterest": "pinterest.com",
    "hulu": "hulu.com", "disney plus": "disneyplus.com", "crunchyroll": "crunchyroll.com", "imdb": "imdb.com"}
_SEARCHES = {
    "google": "https://www.google.com/search?q=", "the web": "https://www.google.com/search?q=",
    "the internet": "https://www.google.com/search?q=", "online": "https://www.google.com/search?q=",
    "youtube": "https://www.youtube.com/results?search_query=", "amazon": "https://www.amazon.com/s?k=",
    "ebay": "https://www.ebay.com/sch/i.html?_nkw=", "wikipedia": "https://en.wikipedia.org/w/index.php?search=",
    "reddit": "https://www.reddit.com/search/?q=", "google images": "https://www.google.com/search?udm=2&q=",
    "google maps": "https://www.google.com/maps/search/", "maps": "https://www.google.com/maps/search/"}
_MUSIC = r"(?: (?:the|my))?(?: (?:music|song|video|media|playback|track))?"
_PLAYER = r"(?: (?:the|my))? (?:(?:music|song|playback) (?:on|in) )?(?:spotify|youtube(?: music)?|itunes|apple music|vlc)"
_KEYS = (       # what is said, which key, how often, what to say about it
    (rf"(?:play|resume|unpause|continue|start|un-pause){_MUSIC}(?: again)?|(?:resume|unpause|un-pause|continue){_PLAYER}", "playpause", 1, "There you go."),
    (r"(?:next|skip)(?: (?:the|this))?(?: (?:song|track|one|video))?", "nexttrack", 1, "Next one."),
    (r"(?:previous|last)(?: (?:song|track|one))|go back (?:a|one) (?:song|track)", "previoustrack", 1, "One back."),
    (r"(?:turn (?:it|the (?:volume|sound|music)) up|volume up|louder|turn up the (?:volume|sound|music))", "volumeup", 5, "Louder."),
    (r"(?:turn (?:it|the (?:volume|sound|music)) down|volume down|quieter|turn down the (?:volume|sound|music))", "volumedown", 5, "Quieter."),
    (r"(?:show (?:me )?(?:the |my )?desktop|(?:minimi[sz]e|hide) (?:everything|all(?: (?:the )?windows)?))", "win+d", 1, "Here's your desktop."),
    (r"(?:take|make) a screenshot|screenshot(?: (?:this|the screen))?", "win+printscreen", 1, "It's in your Pictures, in Screenshots."))


def reflex(said: str, has_app: Callable[[str], str], now: datetime | None = None) -> Answer | None:
    """What to do about a wish that leaves no doubt, or None. has_app gives the real name of an installed app, or ""."""
    plain = re.sub(r"[.!?\s]+$", "", " ".join(said.split()))
    plain = re.sub(_POLITE, "", plain, flags=re.I)
    plain = re.sub(r",? (?:please|for me|now|real quick|thanks|thank you)$", "", plain, flags=re.I).strip()
    words = plain.lower()
    if not words or len(words) > 200:
        return None
    if answer := _clock(words, now or datetime.now()) or _sum(words):
        return _just(Done(answer))
    for pattern, keys, times, reply in _KEYS:
        if re.fullmatch(pattern, words):
            return _just(*[Key(keys)] * times, Done(reply))
    if re.fullmatch(rf"(?:pause|stop)(?:{_MUSIC}|{_PLAYER})", words):       # the key would start it when nothing plays
        return _just(Set("music", "pause"), Done("There you go."))
    return _set(words, has_app) or _arrange(words) or _go(words) or _search(plain) or _open(plain, has_app)


def asks(said: str) -> bool:
    """Whether somebody wants to know something, so that the answer is what it's all about. "Can you pause it?" is no question."""
    plain = re.sub(_POLITE, "", " ".join(said.split()), flags=re.I)
    return bool(re.match(r"""(?:what|who|where|when|why|how|which|whose|is|are|was|were|am|(?:do|have)(?=\ (?:i|we|you|they|my|our|your|any|these|those|people)\b)|does|did|has|should|tell|read|explain|check|find\ out|look\ up
        |summari[sz]e|count|list|translate|compare|calculate|describe|give\ me|see\ if|any)\b""", plain, re.I | re.X)) or plain.endswith("?") and plain == " ".join(said.split())


def memorable(said: str) -> Answer | None:
    """ "Remember that starfish on Discord is my friend Nora", in the user's own words, for a brain that can't do it itself."""
    plain = " ".join(said.split())
    if found := re.fullmatch(r"(?:please )?(?:remember|keep in mind|don['’]?t forget)(?: this)?(?: that\b|:|,) *(.{4,240}?)", plain, re.I):
        return _just(Remember(found[1][:1].upper() + found[1][1:]), Done("I'll remember that."))
    if found := re.fullmatch(r"(?:please )?forget (?:about |that |what I said about )(.{2,80}?)[.!]?", plain, re.I):
        return _just(Forget(found[1]), Done("Forgotten."))
    return None


def _just(*actions: Action) -> Answer:
    return Answer(actions, sure=True)


_LEVEL = r"(\d{1,3}) ?(?:%|percent)?"
_ALL = r"(?:(?:it|the sound|the pc|my pc|the volume|everything|my computer|the computer)\b)"


def _set(words: str, has_app: Callable[[str], str]) -> Answer | None:
    """Volume, brightness, dark mode and the lock."""
    if found := re.fullmatch(rf"(un)?mute(?: {_ALL}| (.+))?", words):
        app, to = has_app(found[2] or ""), "unmute" if found[1] else "mute"
        return None if found[2] and not app else _just(Set("volume", to, app), Done(f"{app or 'The sound'} is {'back' if found[1] else 'muted'}."))
    if re.fullmatch(r"(?:brighter|dimmer|darker)|(?:make|turn) (?:it|the screen|my screen) (?:brighter|dimmer|darker)|dim (?:the|my) screen", words):
        up = "brighter" in words
        return _just(Set("brightness", "+20" if up else "-20"), Done("Brighter." if up else "Dimmer."))
    if found := re.fullmatch(r"(?:(?:turn|switch) (on|off) |(?:switch|change|go|set it|set windows)? ?(?:to )?)?(?:the )?(dark|light) (?:mode|theme)(?: (on|off))?", words):
        dark = (found[2] == "dark") != ("off" in (found[1], found[3]))
        return _just(Set("dark", "on" if dark else "off"), Done(f"{'Dark' if dark else 'Light'} mode it is."))
    if re.fullmatch(r"lock (?:the|my|this) (?:pc|computer|screen|laptop)", words):
        return _just(Set("power", "lock"), Done("Locked."))
    found = (re.fullmatch(rf"(?:set|turn|put|change|make|bring)?(?: (?:the|my))? ?(volume|sound|brightness|screen brightness)(?: (up|down))?(?: (to|by|at))? {_LEVEL}", words)
             or re.fullmatch(rf"(?:turn|bring) (up|down) (?:the|my) (volume|sound|brightness|screen brightness)(?: (to|by))? {_LEVEL}", words))
    if found:
        what, way = (found[1], found[2]) if found[1] not in ("up", "down") else (found[2], found[1])
        level, sign = int(found[4]), {"up": "+", "down": "-"}.get(way or "", "") if found[3] != "to" else ""
        if level > 100 or found[3] == "by" and not sign:
            return None
        what = "brightness" if "brightness" in what else "volume"
        return _just(Set(what, f"{sign}{level}"), Done(f"{what.capitalize()} {'up' if sign == '+' else 'down' if sign else 'at'} {level}%."))
    found = (re.fullmatch(rf"(?:set|turn|put)?(?: the)? ?volume (?:of|for|in|on) (.+?) (?:to|at) {_LEVEL}", words)
             or re.fullmatch(rf"(?:set|turn|put)? ?(.+?)(?:'s)? volume (?:to |at )?{_LEVEL}", words))
    if found and int(found[2]) <= 100 and (app := has_app(found[1])):
        return _just(Set("volume", str(int(found[2])), app), Done(f"{app} at {int(found[2])}%."))
    return None


def _arrange(words: str) -> Answer | None:
    """What to do with the window in front."""
    this = r"(?:this|it|this window|the window|that window|the current window)"
    if found := re.fullmatch(rf"(?:snap|move|put|dock|send) {this} (?:to )?(?:the )?(left|right|top|bottom|middle|center|other (?:screen|monitor))(?: (?:side|half))?", words):
        how = {"middle": "center"}.get(found[1], found[1].split()[0])
        return _just(Arrange(how), Done("There."))
    if (found := re.fullmatch(rf"(maximi[sz]e|minimi[sz]e|restore|close) {this}", words)) and (
            found[1] != "close" or words.endswith("window")):       # "close this" may well mean a tab
        return _just(Arrange({"ma": "max", "mi": "min"}.get(found[1][:2], found[1])), Done("Done."))
    return None


_PAGES = {
    "bluetooth": "bluetooth", "display": "display", "screen": "display", "monitor": "display", "sound": "sound", "audio": "sound", "wifi": "network-wifi",
    "wi-fi": "network-wifi", "network": "network-status", "internet": "network-status", "storage": "storagesense", "mouse": "mousetouchpad",
    "power": "powersleep", "battery": "batterysaver", "notification": "notifications", "notifications": "notifications", "update": "windowsupdate",
    "windows update": "windowsupdate", "startup": "startupapps", "startup apps": "startupapps", "default apps": "defaultapps", "vpn": "network-vpn",
    "background": "personalization-background", "wallpaper": "personalization-background", "taskbar": "taskbar", "microphone": "privacy-microphone",
    "camera": "privacy-webcam", "personalization": "personalization", "theme": "themes", "time": "dateandtime", "date and time": "dateandtime",
    "language": "regionlanguage", "printer": "printers", "keyboard": "easeofaccess-keyboard", "night light": "nightlight", "apps": "appsfeatures"}


def _go(words: str) -> Answer | None:
    """The user's own folders, and the pages of the Windows settings."""
    if found := re.fullmatch(r"(?:open|show|show me|go to)(?: up)?(?: (?:the|my))? (?:(downloads?|documents|pictures)(?: folder)?|(desktop|music|videos?) folder)", words):
        name = {"download": "downloads", "video": "videos"}.get(place := found[1] or found[2], place)
        return _just(File("open", name), Done(f"Here's your {name} folder."))
    if (found := re.fullmatch(r"(?:open|show|show me|go to)(?: up)?(?: (?:the|my))? (.+?) settings", words)) and found[1] in _PAGES:
        return _just(OpenUrl(f"ms-settings:{_PAGES[found[1]]}"), Done(f"Here are the {found[1]} settings."))
    return None


def _open(plain: str, has_app: Callable[[str], str]) -> Answer | None:
    found = re.fullmatch(r"(?:open|launch|start|run|bring up|pull up|go to|switch to|take me to)(?: up)?(?: (?:the|my))? (.+?)(?: (?:app|website|site|page))?",
                         plain, re.I)
    if not found:
        return None
    what = found[1].strip(" \"'")
    if app := has_app(what):
        return _just(OpenApp(app), Done(f"{app} is open."))
    site = _SITES.get(what.lower())
    if site or re.fullmatch(r"(?:https?://)?(?:[\w-]+\.)+(?:com|org|net|edu|gov|io|tv|gg|ai|app|dev|co|me|uk|de|fr|es|it|nl|ca|au)(?:/\S*)?", what, re.I):
        url = "https://" + (site or re.sub("^https?://", "", what, flags=re.I))
        return _just(OpenUrl(url), Done(f"Opened {what}."))
    return None


def _search(plain: str) -> Answer | None:
    where = "|".join(sorted(map(re.escape, _SEARCHES), key=len, reverse=True))
    found = (re.fullmatch(rf"(?:search|look)(?: on)? (?P<place>{where}) for (?P<what>.+)", plain, re.I)
             or re.fullmatch(rf"(?:search|look)(?: for)? (?P<what>.+?) (?:on|in) (?P<place>{where})", plain, re.I)
             or re.fullmatch(r"(?P<place>google|youtube) (?P<what>.+)", plain, re.I))
    if not found or re.search(r"\b(?:and|then) (?:\w+ )?(?:open|click|play|tell|send|buy|add|write|copy|download|pick|find|show|read)\b", found["what"], re.I):
        return None
    place, what = found["place"].lower(), found["what"].strip(" \"'")
    if place in ("google", "youtube") and what.lower() in ("maps", "docs", "drive", "calendar", "music", "images", "chrome", "tv", "studio"):
        return None         # that is the name of something
    return _just(OpenUrl(_SEARCHES[place] + quote_plus(what)), Done(f'Here is what I found for "{what}".'))


# --- things to know without looking ---

def _clock(words: str, now: datetime) -> str:
    if re.fullmatch(r"(?:what time is it|what(?:'s| is) the time|tell me the time|the time)", words):
        return f"It's {clock.time_of(now)}."
    if re.fullmatch(r"(?:what(?:'s| is) (?:the date|today's date|today)|what day is (?:it|today)|what(?:'s| is) the date today)", words):
        return f"It's {now:%A}, {now:%B} {now.day}, {now.year}."
    return ""


_OPERATIONS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow,
               ast.USub: operator.neg, ast.UAdd: operator.pos}


def _sum(words: str) -> str:
    """The answer to plain arithmetic, or ""."""
    found = re.fullmatch(r"(?:what(?:'s| is)|calculate|compute|how much is|work out)? ?(.+?) ?=?", words)
    text = found[1] if found else ""
    for spoken, sign in ((r"square root of (\d[\d.,]*)", r"(\1)**0.5"), (r"(\d[\d.,]*) ?(?:%|percent) of", r"\1/100*"),
                         (r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\b(?:times|multiplied by)\b|[×x·](?= ?[\d(])", "*"),
                         (r"\b(?:divided by|over)\b|÷", "/"), (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"), (r"\^", "**"),
                         (r"(?<=\d),(?=\d{3}\b)", "")):
        text = re.sub(spoken, sign, text)
    if not re.fullmatch(r"[\d.\s()+*/-]{3,100}", text) or not re.search(r"\d ?[+*/-]+ ?[\d(]|\*\*", text) \
            or re.fullmatch(r"\d+(?:[-/.]\d+)+", text.strip()):         # a date, a phone number, a version
        return ""
    try:
        value = _value(ast.parse(text.strip(), mode="eval").body)
    except (SyntaxError, ValueError, ArithmeticError, TypeError, RecursionError):
        return ""
    if isinstance(value, complex) or not math.isfinite(value) or abs(value) > 1e15:
        return ""
    whole = abs(value - round(value)) < 1e-9
    return f"That's {round(value):,}." if whole else f"That's {float(f'{value:.10g}'):,.10g}."


def _value(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPERATIONS:
        return _OPERATIONS[type(node.op)](_value(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATIONS:
        left, right = _value(node.left), _value(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 64 or abs(left) > 1e6):
            raise ValueError("too big")
        return _OPERATIONS[type(node.op)](left, right)
    raise ValueError("not arithmetic")
