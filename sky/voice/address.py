"""Was that for me? "Sky, open Spotify" was. "The sky is blue" wasn't, and neither was "Sky News is on".

Only words are looked at here, so it takes no time and nothing leaves the PC. What slips through is left to Claude, which
may still answer that it wasn't meant.
"""
from __future__ import annotations

import re
from typing import NamedTuple

_NAME = r"(?:sk(?:y|ye|ie|ai)|sky(?:da|ed|ing)(?=\W*$))"       # what the speech model makes of it, also when it's shouted
_LEAD = r"(?:hey|hi|hello|hall[oå]|hola|ol[áa]|oi|ehi|hé|hej|hei|salut|ciao|yo|o?h|ok(?:ay)?|uh+|um+|so|and|now|well|al(?:l )?right|please|listen(?: up)?|good (?:morning|evening))"
_FIRST = re.compile(rf"\W*(?:{_LEAD}\W+){{0,3}}{_NAME}\b(?P<pause>['’]s\b|[^\w'’]*)(?P<rest>.*)", re.I | re.S)
_LAST = re.compile(rf"(?P<rest>.+?)\s*[,;.!?]\s*(?:(?:hey|please|okay|ok),?\s+)?{_NAME}\W*", re.I | re.S)
# "Sky" and one of these without a pause in between is about the sky, or something that is called that.
_SUBJECT = re.compile(r"""(?:is|was|isn['’]?t|wasn['’]?t|looks?|looked|are|were|has|had|got|gets|turn(?:s|ed)\ (?:red|blue|gr[ae]y|dark|black|orange|pink|purple|green)|went|goes|seem(?:s|ed)|fell|falls|will|would
    |full|above|over|below|behind|outside|tonight|today|blue|red|grey|gray|high|news|sports?|box|lines?|lights?|walker|diving|divers?|scrapers?|rim|ward|bar
    |lounge|tv|q|bet|bridge|wars?|block|factory|land|city|colou?r(?:ed)?|with|at|and|or|that|which|of|in|on)\b""", re.I | re.X)
_VERBS = r"""open|close|play|pause|stop|start|launch|run|show|hide|search|find|look|google|turn|set|mute|unmute|make|create|write|type|send|call|text
    |message|reply|answer|read|check|tell|remind|save|delete|remove|move|copy|put|snap|maximi[sz]e|minimi[sz]e|scroll|click|press|go|switch|download|install|update
    |take|record|add|change|rename|print|share|e?-?mail|order|buy|book|translate|summari[sz]e|explain|calculate|convert|undo|redo|repeat|skip|lock|restart|shut|zoom
    |select|paste|cut|sort|clean|organi[sz]e|fix|use|try|give|bring|pull|draw|paint|resume|cancel|help|keep|leave|quit|exit|log|sign|connect|disconnect|enable|disable
    |increase|decrease|raise|lower|dim|refresh|reload|upload|join|watch|continue|dance"""
_ORDER = re.compile(rf"""(?:(?:please|now|then|also|and|okay|ok|actually|no|yes|yeah|wait|uh+|um+|oh|sorry|thanks|thank\ you|just|maybe|instead)\W+){{0,3}}(?:
    (?:(?:can|could|would|will)\ you|i\ (?:need|want|would\ like)(?:\ you)?\ to|i['’]d\ like\ (?:you\ )?to|let['’]?s|try\ to|go\ (?:ahead\ )?and|you\ can|don['’]?t)\ .+
    | (?:{_VERBS})\b(?!['’]).* | (?:next|previous|last)\ (?:song|track|one|video|page|tab).* | louder|quieter|brighter|darker|faster|slower|never\ ?mind|again|(?:volume|brightness)\b.*
    | (?:what(?:['’]?s)?|who(?:['’]?s)?|where(?:['’]?s)?|when(?:['’]?s)?|why|how(?:['’]?s)?|which|is|are|do|does|did|can|could|will|should)\b.*\?)\W*""", re.I | re.X | re.S)
# Nobody ends a wish like this. More is coming.
_HANGING = re.compile(r"""(?:\b(?:and|or|the|an?|to|for|of|in|on|with|my|your|then|but|is|are|um+|uh+|like|from|at|by|into|called|named|about|because|so|if|when|that\ says|saying)
    |[,–—:-]|\.\.\.|…)\s*[.…]*\s*$""", re.I | re.X)


# Two things the speech model writes for "Yo Sky" and, after a breath, for "Sky, open it". No sentence about the sky goes on like that.
_GLUED = re.compile(r"\b(hey|yo|hi|ok|okay)(?=sk(?:y|ye)\b)", re.I)
_BREATH = re.compile(rf"^\W*the\s+(?={_NAME}\W+(?:open|close|play|pause|stop|start|launch|search|find|google|turn|set|mute|unmute|make|create|write|type|send"
                     r"|tell|remind|delete|remove|move|copy|put|go|switch|can\ you)\b(?!['’]))", re.I)
# "Sky, dance" in one breath is a film studio to it, or something that has happened.
_STUDIO = re.compile(r"\b(sk(?:y|ye|ie))[ ,.!]*danc(?:e|es|ed|e?y|ing)(?=\W*$|\W+(?:for|to|with|along|please|now|again|a)\b)", re.I)


def _tidy(text: str) -> str:
    return _STUDIO.sub(r"\1, dance", _BREATH.sub("", _GLUED.sub(r"\1 ", " ".join(text.split()))))


def called(text: str, after: float = 0.0) -> bool:
    """Whether somebody begins to talk to us, going by what they have said so far. "The sky" and "I saw Sky" don't count.
    `after` is how many seconds they had talked when something like our name came up. The speech model knows that name and
    likes to hear it, but a second into a sentence there must be a "hey" or two in front of it."""
    text = _tidy(text)
    found = _start(text)
    if found is None:
        return False
    first = re.search(_NAME, text[found.start():], re.I)
    return after <= 0.45 + 0.65 * len(text[:found.start() + first.start()].split()) if first else False


def _start(text: str) -> re.Match[str] | None:
    """Our name where one says it to get somebody's attention: at the start, of all of it or of a later sentence."""
    starts = [0, *(end.end() for end in re.finditer(r"[.!?…]\s+", text))]
    return next((found for at in starts if (found := _FIRST.fullmatch(text, at))), None)


def words_for_us(text: str) -> str | None:
    """What somebody wants from us, "" when they only called, and None when they weren't talking to us."""
    text = _tidy(text)
    if found := _start(text):
        pause, rest = found["pause"], found["rest"].strip()
        if not re.search(r"\w", rest):
            return "" if "s" not in pause.lower() else None
        about = pause.lower().endswith("s") or _SUBJECT.match(rest) and not (re.search(r"[,.!?;:…-]", pause) and not _STATES.match(rest))
        if about and not re.split(r"(?<=[.!?])\s", rest)[0].endswith("?"):
            return None
        rest = re.sub(rf"^(?:{_LEAD}\W+)?{_NAME}\b[^\w'’]+(?=\w)", "", rest, flags=re.I)         # "Sky. Sky, open it."
        if not re.search(r"[,.!?;:…-]", pause):
            rest = re.sub(rf"^({_VERBS})e?s\b", lambda verb: verb[1], rest, flags=re.I)         # "Sky opens Spotify": misheard
        return rest[:1].upper() + rest[1:]
    if found := _LAST.fullmatch(text):
        wish = found["rest"].strip() + ("?" if text.endswith("?") else "")
        return wish if is_wish(wish) else None
    return None


_STATES = re.compile(r"(?:is|was|isn['’]?t|wasn['’]?t|looks?|looked|has|had)\b", re.I)


def is_wish(text: str) -> bool:
    """Whether this sounds like something one says to an assistant: an order, or a question. For words without a name in front."""
    text = " ".join(text.split())
    return bool(_ORDER.fullmatch(text)) and len(text.split()) <= 40


def goes_on(text: str) -> bool:
    """The same in the middle of something we do for somebody. Then it may also be a correction: "no, the other one"."""
    text = " ".join(text.split())
    return is_wish(text) or says_stop(text) or says_wait(text) is not None or keeps_listening(text) is not None \
        or len(text.split()) <= 12 and bool(_CORRECTS.fullmatch(text) or re.match(r"(?:no|nope|yes|yeah),? (?:not|the|that|this|it|in|on|to|do|don)\b", text, re.I))


def says_wait(text: str) -> bool | None:
    """"Hold on" is True and "keep going" is False. None for anything else."""
    plain = _plain(text)
    if re.fullmatch(r"(?:(?:no|okay|ok|oh|uh+)\s+)?(?:wait|hold on|hang on|hold it|pause|wait a (?:second|sec|minute|moment)|one (?:second|sec|moment)|give me a (?:second|sec|minute|moment))(?:\s+(?:please|a (?:second|sec|minute|moment)|sky))*", plain):
        return True
    return False if re.fullmatch(r"(?:(?:okay|ok|alright|all right|yes|yeah)\s+)?(?:go on|carry on|keep going|continue|go ahead|resume)(?:\s+(?:please|then|now))*", plain) else None


_STAY = r"""(?:(?:turn\ on|start|enter|go\ into|switch\ on|enable|activate)\s+)?(?:active\ listening|listening\ mode|conversation\ mode|always\ listen(?:ing)?)(?:\s+mode)?(?:\s+on)?
    | (?:keep|start|stay)\ listening(?:\ to\ me)?(?:\ now)? | listen\ to\ me | (?:always|just)\ listen(?:\ to\ me)? | stay\ with\ me | keep\ your\ ears\ open | don['’]?t\ (?:go\ away|stop\ listening) | stay\ (?:here|on|around)"""
_LEAVE = r"""(?:(?:turn\ off|stop|end|leave|exit|quit|switch\ off|disable|deactivate)\s+)(?:the\ )?(?:active\ listening|listening\ mode|conversation\ mode|always\ listening)(?:\s+mode)?
    | (?:you\ can\ )?stop\ listening(?:\ to\ me)?(?:\ now)? | don['’]?t\ listen(?:\ to\ me)?(?:\ any\ ?more)?"""
_BYE = r"""that['’]?s\ (?:it|all|everything)(?:\ for\ now|\ for\ today|\ thanks|\ thank\ you)* | that\ (?:is|was|will\ be|['’]?ll\ be)\ (?:it|all|everything)(?:\ for\ now|\ thanks|\ thank\ you)* | (?:good)?bye(?:\ bye)?
    | you\ can\ go(?:\ now)? | go\ (?:to\ sleep|away) | i['’]?m\ (?:done|good|finished)(?:\ now|\ here|\ thanks|\ thank\ you)* | we['’]?re\ (?:done|good) | nothing\ else | leave\ me\ alone"""


def keeps_listening(text: str, staying: bool = False) -> bool | None:
    """Whether somebody wants us to go on listening without our name: True for "keep listening", False for "stop listening",
    and for "that's all" while we do. None for anything else."""
    plain = re.sub(r"^(?:(?:okay|ok|alright|all right|thanks|thank you|please|can you|could you|great|cool|perfect|no)\s+)+|\s+(?:please|sky|okay|ok)$", "", _plain(text))
    if re.fullmatch(_STAY, plain, re.X):
        return True
    return False if re.fullmatch(_LEAVE + ("|" + _BYE if staying else ""), plain, re.X) else None


_DANCES = r"""(?:let['’]?s\ |start\ |keep\ |do\ a\ (?:little\ )?|show\ me\ (?:a\ |how\ (?:to|you)\ )?|(?:have|want)\ (?:to|a)\ )?danc(?:e|ing)
    | (?:show\ me\ (?:your|some)|bust\ (?:a|some)|do\ your)\ (?:best\ )?(?:dance\ )?moves? | get\ down | boogie | shake\ it | dance\ party
    | (?:(?:do|dance|show\ me)\ (?:the|a|your)\ (?:little\ )?)?(?P<move>moon\ ?walk|robot|spin|twist|lean|jump)(?:\ dance)?"""
_WHO = r"""^(?:(?:okay|ok|alright|all\ right|please|now|and|hey|come\ on|can\ you|could\ you|will\ you|would\ you|just|yeah|yes)\s+)*
    (?:(?:make|let|have|get|i\ want)\s+(?:you(?:rself)?|him|her|it|(?:the|your|that)\ (?:little\ )?(?:emoji|dude|guy|man|ball|orb|thing|icon|character|sky))\s+(?:to\s+)?)?"""
_TO_WHAT = r"""(?:\ (?:for|with)\ me|\ to\ (?:it|what(?:ever)?(?:['’]?s|\ is)|(?:this|that|the|my)(?:\ (?:music|song|beat|track|tune))?(?:\ (?:that['’]?s|that\ is))?)
    (?:\ (?:playing|on))?(?:\ on\ (?:my|the|this)\ (?:pc|computer))?|\ a\ (?:little|bit)|\ again|\ some\ more|\ (?:now|please|sky|then))*"""


def dances(text: str) -> str | None:
    """Whether somebody wants to see it dance: the move they ask for, "dance" for any, "" for "stop dancing", and None for anything else."""
    plain = re.sub(_WHO, "", _plain(text), flags=re.X)
    if re.fullmatch(r"(?:stop|quit|no more|enough|end|that['’]?s enough|enough with|don['’]?t|you can stop)(?: the| that| of the| your)? danc(?:e|ing)(?: now| please| sky)*", plain):
        return ""
    found = re.fullmatch(rf"(?:{_DANCES}){_TO_WHAT}", plain, re.X)
    if not found or plain in ("robot", "spin", "twist", "lean", "jump", "get down", "shake it"):       # alone they could mean anything
        return None
    return (found["move"] or "dance").replace(" ", "")


def is_kind(text: str) -> str:
    """Somebody says something nice: "thanks", or "praise". "" for anything else."""
    plain = re.sub(r"^(?:(?:oh|ok|okay|wow|haha|aw|yes|great|cool|perfect|sweet)\s+)+(?=\w)|\s+(?:sky|buddy|man|dude|little guy|my friend)$", "", _plain(text))
    if re.fullmatch(r"(?:(?:many )?thanks|thank you|thx|ty|cheers|much appreciated|i appreciate (?:it|that|you))(?: (?:so|very) much| a (?:lot|bunch|million)| again| for (?:that|this|your help|the help|everything))*", plain):
        return "thanks"
    return "praise" if re.fullmatch(r"(?:good|great|nice|amazing|awesome|excellent|fantastic) (?:job|work|one|boy|girl|bot)|well done|nicely done|(?:you'?re|you are) (?:so |really |the |very |just )*(?:best|great|awesome|cute|amazing|adorable|"
                                    r"sweet|funny|cool|good|nice|helpful|a (?:genius|star|legend|lifesaver))|(?:i )?love (?:you|it|that)|i like you|that was (?:great|awesome|amazing|perfect)", plain) else ""


def wants_ideas(text: str) -> bool:
    """ "What can you do?" """
    return bool(re.fullmatch(r"(?:hey |okay |ok |so |sky |and )*(?:what (?:can|else can|all can) (?:you|i|we) (?:do|say|ask(?: you)?|help(?: me)? with|do for me)|what are you (?:able to do|capable of|good for)|(?:help|help me)"
                             r"|show me what you can do|(?:give|show) me (?:some )?(?:ideas|examples)|what (?:commands|things) (?:can i (?:say|use)|do you (?:know|understand)))(?: with (?:this|you))?(?: sky)?", _plain(text)))


def again(text: str) -> str:
    """Whether it's about our last answer: "say" to hear it again, "copy" to have it on the clipboard, or "" for something else."""
    plain = re.sub(r"^(?:(?:sorry|wait|okay|ok|um+|uh+|please|and|(?:can|could) you|(?:can|could) i),? )+| please$", "", _plain(text))
    if re.fullmatch(r"(?:what (?:did|do) you (?:just )?(?:say|said|answer|tell me)|say (?:that|it) (?:again|one more time|once more)|(?:repeat|replay) (?:that|it|yourself|your(?: last)? answer|the(?: last)? answer)"
                    r"|(?:come again|pardon(?: me)?|once more|one more time)|what was (?:that|(?:your|the)(?: last)? answer)|i (?:didn'?t|did not) (?:catch|hear|get) (?:that|it|you)"
                    r"|(?:show|read|tell|give)(?: me)? (?:your|the) (?:last|latest|previous) (?:answer|reply|response)|(?:hear|see) (?:that|it|your last answer) again)(?: again)?", plain):
        return "say"
    if re.fullmatch(r"(?:copy|(?:put|get)) (?:that|your(?: last)? (?:answer|reply|response)|the(?: last)? (?:answer|reply|response)|that answer|what you (?:just )?said)(?: (?:in)?(?:to|on) (?:my|the) clipboard)?", plain) \
            and (plain.startswith("copy") or "clipboard" in plain):
        return "copy"
    return ""


def unfinished(text: str) -> bool:
    """Whether somebody probably only stopped to think."""
    return bool(_HANGING.search(text.strip()))


def about_bell(text: str) -> float | None:
    """What somebody says to a bell that rings: 0 for "okay, enough", or for how many seconds it should be quiet. None if it's about something else."""
    from ..reminders import duration
    plain = _plain(text)
    if says_stop(text) or re.fullmatch(r"(?:(?:okay|ok|alright|all right|yes|yeah|yep|got it|thanks?|thank you|i'?m up|i am up|i'?m awake|done|fine|cool|great|enough|quiet|hush|be quiet|dismiss|sure"
                                       r"|(?:turn|switch|shut) (?:it|that|this|(?:the|my|that|this) (?:alarm|timer|reminder|bell|noise|sound)) off|(?:the )?(?:alarm|timer) off|off|please|on it|will do"
                                       r"|(?:turn off|switch off|shut off|stop|cancel|end|silence|mute|dismiss|kill|clear|delete|remove)(?: (?:it|that|this|(?:(?:the|my|that|this) )?(?:alarm|timer|reminder|bell|noise|sound|ringing)))?)[ ,]*)+",
                                       plain):
        return 0.0
    if found := re.fullmatch(r"(?:okay |ok |please )?(?:snooze|later|not now|remind me (?:again |later)?|again|wait|give me|ask me again)?(?: ?(?:in|for|another))? ?(.*?)(?: (?:more|longer|again))?", plain):
        seconds = duration(re.sub(r"\b(\w+) more (?=minute|hour|second)", r"\1 ", found[1])) if found[1] else 300.0 if re.search(r"snooze|later|not now|again", plain) else None
        if seconds and seconds <= 86400:
            return seconds
    return None


def says_stop(text: str) -> bool:
    return bool(re.fullmatch(r"\W*(?:please |just |no,? |okay |ok )?(?:stop|cancel|quit|abort|halt|never ?mind|forget it|shut up)(?: (?:it|that|this|now|please|everything|right there))?\W*",
                             text, re.I))


# --- answers to a question that is open ---

class Reply(NamedTuple):
    """What somebody said while we were waiting for a yes."""
    kind: str               # "yes", "no", "change" = what they want instead, "almost" = a yes that may be for somebody else,
    words: str = ""         # "called" = only our name, "" = not for us
    named: bool = False     # they said our name, so it was for us beyond doubt


_SURE = r"""(?:yes|yeah|yep|yup|ya|sure(?:\ thing)?|ok|okay|alright|all\ right|correct|right|exactly|perfect|absolutely|definitely|go(?:\ ahead)?|go\ for\ it
    |do\ (?:it|that)|please(?:\ do)?|confirm(?:ed)?|approved?|(?:(?:that|it)\ (?:is|looks)|(?:that|it)['’]?s|looks|sounds)\ (?:good|great|right|fine|correct|perfect))"""
_IT = r"(?:\s+(?:it|this|that|them|now|please|the\ (?:message|text|mail|e-?mail|file|command)))*"
_NOPE = r"""(?:(?:no|nope|nah|please|oh|uh+|um+|actually|wait|okay|ok)\s+){0,3}(?:no|nope|nah|no\ thanks?|no\ thank\ you|don['’]?t(?:\ do\ (?:it|that))?|do\ not(?:\ do\ (?:it|that))?
    |not\ (?:yet|now)|cancel(?:\ (?:it|that))?|never\ ?mind|forget\ it|stop(?:\ (?:it|that))?)"""
# Said right after the question, but without our name. It is about the question if it sounds like one of these.
_CORRECTS = re.compile(r"""(?:(?:no|nope|nah|wait|sorry|oh|uh+|um+|okay|ok|yes|yeah|but|and|well|actually)\W+){0,3}
    (?: (?:not\ (?:there|that|this|the|to|in|on|him|her|them|his|it|like|here)|wrong|change|reword|rephrase|shorten|spell|remove|replace|leave\ out|make\ it|say|write
          |the\ other|just\ (?:say|write))\b.*
      | (?:to|in|into|on)\ (?:the|a|his|her|their|my|our)\ .* | .*\b(?:instead|dms?|direct\ messages?|wrong\ (?:one|chat|channel|person|server|window|guy|name))\b.*
      | (?:i\ (?:said|meant|mean)|(?:that['’]?s|that\ (?:is|was)|it['’]?s|this\ is)\ (?:the\ wrong|not))\b.* )""", re.I | re.X | re.S)


def expected(button: str) -> str:
    """What people are likely to say to a question with this yes button, for the speech model. Short words are hard to get."""
    label = _label(button).capitalize()
    return f" {label}. {_verb(button).capitalize()}. No. No, don't{' ' + label.lower() if label.lower().endswith((' it', ' this', ' that')) else ''}."


def _label(button: str) -> str:
    return " ".join(re.sub(r"[^\w\s'’]", "", button.lower()).split())


def _verb(button: str) -> str:
    return re.sub(r"\s+(?:it|this|that|them|anyway)$", "", _label(button))


def reply(text: str, button: str) -> Reply:
    """What somebody says to a question whose yes button is called "Send it". Without our name in it only the words on the
    button count as a yes, because "yeah" may be for somebody else in the room; and then what they want changed has to
    sound like it."""
    label, verb = _label(button), _verb(button)
    text = re.sub(rf"\b(sky)(?={re.escape(verb)}\b)", r"\1 ", " ".join(text.split()), flags=re.I)       # "SkySend"
    text = re.sub(r"^((?:\W*(?:hey\W+)?sky\W+)?)know\b(?=\W*$|\s+(?:the|not|don|that|to|in)\b)", r"\1No,", text, flags=re.I)
    does = rf"(?:(?:{_SURE}|and|then|just|so|oh|uh+|um+|hey)\s+){{0,4}}(?:{re.escape(verb)}{'|sand' if verb == 'send' else ''}){_IT}"

    def agrees(said: str, named: bool) -> bool:
        plain = _plain(said)
        return plain == label or bool(re.fullmatch(does, plain, re.X) or named and re.fullmatch(rf"{_SURE}(?:\s+{_SURE}){{0,3}}", plain, re.X))

    words = words_for_us(text)
    if words is None and (found := _start(_tidy(text))) and agrees(found["rest"], True):
        words = found["rest"]                       # "Sky, looks good, send it" isn't about the weather now
    named = words is not None
    words = " ".join((words if named else text).split())
    plain = _plain(words)
    if not plain:
        return Reply("called" if named else "", "", named)
    if agrees(words, named) and (named or not words.endswith("?")):
        return Reply("yes", words, named)
    if re.fullmatch(rf"{_NOPE}(?:\s+(?:don['’]?t\s+)?{re.escape(verb)}{_IT})?", plain, re.X) or says_stop(words):
        return Reply("no", words, named)
    if named:
        return Reply("change", words, True)
    if agrees(words, True):
        return Reply("almost", words)
    wants = re.match(rf"(?:(?:no|yes|yeah|okay|ok|wait|actually|please|just)\s+){{0,3}}{re.escape(verb)}\s+\w", plain)
    if len(plain.split()) <= 25 and not words.endswith("?") and "already" not in plain and (wants or _CORRECTS.fullmatch(words)):
        return Reply("change", words)
    return Reply("")


def _plain(words: str) -> str:
    return " ".join(re.sub(r"[^\w\s'’]+", " ", words.lower()).split())
