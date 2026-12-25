"""Which questions are worth the interruption, for somebody who only wants to be stopped before the worst.

judge.py and backstage.py find everything that could be hard to take back. Whoever has "Big things" in the settings doesn't
want to hear about most of that: what they asked for just happens, be it a message, a download or a restart. What stays is
money, what is gone for good, and what nobody asked for, because that is how it looks when a web page has talked the model
into something. The user's own words decide which it is, never what the model says about it.
"""
from __future__ import annotations

import re
from collections.abc import Callable

from ..contracts import Approval
from ..voice import tongues
from . import commands
from .commands import RUNS, Command


def _verbs(words: str) -> re.Pattern[str]:
    """These words where somebody says what they want done: at the start of a sentence, or after "and", "please" and the like."""
    return re.compile(r"(?:^|[\n,.;:!?\"]|\b(?:and|then|to|please|you|sky|just|now|also|go|lets|let['’]s|or|want|gonna|wanna|should|need|first|finally|next|so|ok|okay|hey|quickly"
                      r"|actually|instead|again|maybe|could|can|will|would|but|i|we|i['’]ll|go ahead|stop|start)\b)\s*(?:" + re.sub(r"\s+", "", words).replace("_", r"\s+") + r")\b", re.I)


_WANTS = {
    "send": _verbs(r"""text(?!_(?:files?|box|fields?|editor|documents?)\b) | texting | messag(?:e|ing) | msg | dm | tell(?!_(?:me|us)\b) | telling | say | saying | reply | replying | respond | responding | answer
        | send | sending | resend | shoot | write | writing | ask(?!_(?:me|us)\b) | asking | post | posting | repost | comment | tweet | share | sharing | submit | submitting | publish | publishing
        | upload | uploading | invite | inviting | call | calling | ring | dial | phone | facetime | join | joining | hop | follow | like(?!_(?:an?|the|that|this|it|when|to|if)\b) | heart | react
        | upvote | downvote | vote | apply | applying | e-?mail | mail | let_(?!me\b)\w+(?:_\w+){0,4}_know | wish | thank | congratulate | ping | remind(?!_me\b) | forward | announce | report
        | rsvp | fill | register | sign | book | reserve | request | finish | complete | hand | turn_in | enter | push | commit | merge | create | make | open_(?:an?_|the_|new_)*(?:issue|ticket
        |pull_request|pr|discussion) | stream | streaming | broadcast | schedule | order | confirm | accept | introduce | warn | greet | notify | inform | pass | put | add | save | set | type | give
        | leave_(?:an?|him|her|them|my) | use | draft"""),
    "delete": _verbs(r"""delet\w+ | remov\w+ | eras\w+ | trash | bin | get_(?:rid|(?:it|that|them|this)_off) | clear\w* | clean\w* | throw\w* | toss | discard\w* | dump | uninstall\w* | wipe | empty | reset\w*
        | replac\w+ | overwrit\w+ | revert\w* | undo | roll | block\w* | unfriend | unfollow | unsubscrib\w+ | leav\w+ | sign_(?:me_|us_)?(?:out|off) | log_(?:me_|us_)?(?:out|off) | log(?:out|off)
        | kick\w* | ban | revoke | unlink | unpair | forget | deactivat\w+ | disabl\w+ | turn\w* | switch\w* | shut\w* | kill\w* | terminat\w+ | end | ending | stop\w* | quit\w* | clos\w+
        | exit\w* | cancel\w* | restor\w+ | abandon | tidy | purge | shred | destroy | drop | take | cut | unpin | unshare | unlike | hang | disconnect | archiv\w+ | mute | chang\w+ | updat\w+
        | rewrit\w+ | edit | fix | format | save | rename | organi[sz]e | mark | pick | move | swap | translat\w+ | correct | write | type | put | fill | set | make"""),
    "install": _verbs(r"""install\w* | reinstall\w* | download\w* | get | getting | grab | fetch | updat\w+ | upgrad\w+ | set_?up | setting_up | add | patch | need | want | put | run | open | launch | start
        | mod | try | use"""),
    "run": _verbs(r"""run | running | open | opening | start | starting | launch\w* | execut\w+ | play | install\w* | download\w* | set_?up | setting_up | try | use | boot | fire | double-?click
        | extract | unzip | test\w* | build\w* | debug\w* | compil\w+ | deploy\w* | merge | push | paste | type | enter | finish | make | create | do"""),
    "system": _verbs(r"shut\w* | turn\w* | power\w* | switch\w* | restart\w* | re-?boot\w* | log_?(?:me_)?(?:off|out) | sign_(?:me_)?(?:out|off) | hibernat\w+ | sleep | lock | nap"),
    "account": _verbs(r"sign\w* | register\w* | join\w* | enroll | make | create | set_?up | get | open | log | login"),
    "allow": _verbs(r"""call | join\w* | meet | record\w* | connect\w* | link | sign | log | login | shar\w+ | allow\w* | authori[sz]\w+ | grant | give | enabl\w+ | turn | set_?up | install | pair | accept
        | approve | permit | use | add | let | trust | switch | stream\w*"""),
}
_NOT = {    # "write it but don't send it"
    "send": r"send|sending|post|posting|submit|submitting|publish|reply|share|upload", "delete": r"delete|remove|erase|discard|clear|deleting|removing",
    "install": r"install|installing|download|update", "run": r"run|open|start|execute", "system": r"restart|reboot|shut|turn", "account": r"sign|register|create", "allow": r"allow|accept|share"}

# The same for people who talk to us in one of the languages in voice/tongues.py: the beginnings of words, and what turns them around.
# When in doubt a wish isn't recognized, and that means one question more.
_ABROAD = {
    "de": {"send": "schreib schick send antwort sag teil poste veröffentlich ruf lad mail kommentier meld", "delete": "lösch entfern leer räum wirf werf verwirf schließ beend stopp deinstallier ersetz überschreib änder korrigier",
           "install": "installier lad hol aktualisier update", "run": "start öffn führ spiel mach bau", "system": "herunterfahr fahr schalt neustart sperr ruhezustand", "account": "registrier anmeld erstell", "allow": "erlaub lass verbind"},
    "es": {"send": "escrib enví envi mand respond contest dile diles publica publiqu compart llam invit sub", "delete": "borr elimin quit vací vaci limpi cierr cerrar desinstal reemplaz sustitu cambi corrig correg",
           "install": "instal descarg actualiz baj", "run": "abr ejecut inici lanz jueg jug pon haz", "system": "apag reinici bloque suspend", "account": "registr crea regístr", "allow": "permit conect autori"},
    "fr": {"send": "écri envoi envoy répond dis-lui dis-leur publie partag appel invit poste", "delete": "supprim efface enlèv enlev vide nettoi nettoy ferm désinstall remplac chang corrig",
           "install": "install télécharg mets", "run": "ouvr lance exécut démarr jou fais", "system": "étein redémarr verrouill", "account": "inscri crée créer", "allow": "autoris permet connect"},
    "it": {"send": "scriv invi mand rispond digli dille pubblic condivid chiam invit caric", "delete": "cancell elimin rimuov svuot pulisc puli chiud disinstall sostitu cambi corregg",
           "install": "install scaric aggiorn", "run": "apr avvi esegu lanci gioc fai", "system": "spegn riavvi blocc sospend", "account": "iscriv registr crea", "allow": "consent permett colleg"},
    "pt": {"send": "escrev envi mand respond diga diz publiqu publica compartilh partilh lig convid", "delete": "apag exclu remov elimin limp esvazi fech desinstal substitu mud troc corrig corrij",
           "install": "instal baix descarreg atualiz actualiz", "run": "abr abra execut inici jog rod faz faça", "system": "deslig reinici bloque suspend", "account": "registr cadastr cri", "allow": "permit deix conect autoriz"},
    "nl": {"send": "schrijf stuur sturen verstuur verzend antwoord zeg bel deel plaats nodig", "delete": "verwijder wis gooi leeg opruim ruim sluit verander vervang corrigeer",
           "install": "installeer download haal update werk", "run": "open start voer speel draai maak", "system": "afsluit herstart vergrendel sluit", "account": "registreer aanmeld meld maak", "allow": "verbind laat"},
}
_NOT_ABROAD = {"de": "nicht nichts nie kein keine keinen ohne", "es": "no nunca sin", "fr": "ne n pas jamais sans", "it": "non mai senza", "pt": "não nunca sem", "nl": "niet nooit geen zonder"}
_language = "en"


def speaks(language: str) -> None:
    """Which language the user's own words are in, most of the time."""
    global _language
    _language = language if language in _ABROAD else "en"


def _wants_abroad(kind: str, task: str) -> bool:
    words = re.findall(r"[^\W\d_][^\W\d_-]*", task.lower())
    return any(word.startswith(tuple(_ABROAD[_language][kind].split())) for word in words) and not set(words) & set(_NOT_ABROAD[_language].split())


# What is gone for good, and the two cases where a word from the user is enough.
_GONE = re.compile(r"""permanent | for\ good | forever | \b(?:can(?:not|['’]?t|\ not)|won['’]?t)\ be\ (?:undone|recovered|reversed|restored) | irreversibl | will\ be\ (?:lost|gone|erased|deleted|removed)
    | \blose\ (?:any|your|all|everything) | won't\ go\ to\ the\ recycle\ bin | \bempty\b.{0,20}\b(?:bin|trash|junk|spam) | "empty" | \b(?:purge|shred|wipe|erase|destroy|deactivate)\b
    | \bformat\b | factory | \breset\ (?:(?:this|your|my|the)\ )?(?:pc|computer|device|windows|phone) | sdelete | cipher | diskpart
    | \b(?:delete|remove|clear|discard|close)\b[^\n"]{0,40}\b(?:accounts?|servers?|repositor\w+|repos?|projects?|workspaces?|organi[sz]ations?|databases?|pages?|sites?|websites?|profiles?|worlds?
      |characters?|saves?|save[d ]*(?:games?|data|files?)|backups?|partitions?|volumes?|drives?|disks?|buckets?|vaults?|wallets?|keys?|passwords?|conversations?|chats?)\b
    | \b(?:delete|remove)\b[^\n"]{0,20}\b(?:everything|all)\b""", re.I | re.X)
_UNSAVED = re.compile(r"unsaved|(?:don.?t|do not|never) save|without saving|save .{0,80}\?|already exists|\b(?:replace|overwrite)\b", re.I)
_FINE_BY_THEM = re.compile(r"without saving|(?:do ?n.?t|do not|never|not|no need to) save|discard|throw (?:it|that|them|the changes) away|replac|overwrit|over ?write|same (?:name|file)|over the (?:old|other)"
                           r"|updat|save (?:it )?(?:over|again)", re.I)

_SMALL = re.compile(r"(?:clear|reset|revert|unpin)(?: (?:the )?(?:console|logs?|output|search|selection|form|view|layout|zoom|filters?|fields?|input|text|notifications?))?", re.I)

# What opens a door, whoever wants it opened.
_GUARDED = re.compile(r"""\bmacros?\b | enable\ content | \bremote\b | control\ (?:of|over)\ | anyway | unsafe | not\ secure | certificate | password | \bpayments?\b | not\ a\ robot | \bhuman\b | anti-?virus
    | defender | firewall | real-?time\ protection | tamper | smart-?screen | user\ account\ control | bitlocker | core\ isolation | memory\ integrity | dangerous | harmful | malicious | malware
    | \bvirus | unrecogni[sz]ed | protected\ your\ pc | unknown\ publisher | diskpart | bcdedit | \bformat\b""", re.I | re.X)
_LETS_IN = re.compile(r"camera|microphone|location|notification|clipboard|contacts|calendar|access|permission|authori[sz]e|\bgrant|\btrust\b|\bpermit|\ballow\b", re.I)
_SIGNS_UP = re.compile(r"sign up|register|create (?:\w+ )?account", re.I)
_ON_AIR = re.compile(r"\b(?:call|meeting|voice|video|record|camera|cam|mic|microphone|location|near|directions|maps?|notif\w*|screen|stream)\b", re.I)
_THAT_ONE = re.compile(r"\b(?:it|that|this|them|the (?:\w+ )?(?:file|program|exe|app|installer|setup|download|game|script|shortcut|one)|what i (?:just )?downloaded|my (?:latest |last |new )?download)\b", re.I)
_EVERYWHERE = set("exe msi zip bat cmd lnk setup install installer update updater win windows bit the and for new file app program download downloads latest final version".split())


# Whoever only wants to know something hasn't asked for anything to be changed.
_ASKS = re.compile(r"""\W*(?:(?:hey|hi|hello|ok(?:ay)?|so|well|please|sky|now|just|quickly|also|and|then|(?:can|could|would|will)\s+you|i\s+(?:want|need)\s+you\s+to)\b\W*)*
    (?:what|who|whose|where|when|why|which|how|is|are|was|were|does|did|has|do(?=\s+(?:i|we|you|they|my|these|those|people)\b)|have(?=\s+(?:i|we|you|they)\b)|will|summari[sz]e|sum\s+up|read
    |explain|describe|tell\s+(?:me|us)|show\s+(?:me|us)|translate|look|find\s+out|search|google|check|count|compare|define|analy[sz]e|watch|figure\s+out|list
    |give\s+me\s+(?:(?:an?|the)\s+)?(?:\w+\s+)?(?:summary|overview|gist|list|idea|answer|rundown))\b""", re.I | re.X)
_HOW = re.compile(r"\bhow\s+(?:do|does|did|can|could|would|should|to|come)\b", re.I)
_DOES = _verbs(r"""mov\w+ | cop(?:y|ies|ying) | renam\w+ | sort\w* | organi[sz]\w+ | tidy | clean\w* | clear\w* | delet\w+ | remov\w+ | eras\w+ | empty | trash | creat\w+ | mak\w+ | build\w* | set\w* | chang\w+
    | switch\w* | turn\w* | fix\w* | repair\w* | solve | reset\w* | restart\w* | re-?boot\w* | shut\w* | start\w* | stop\w* | kill\w* | clos\w+ | end | quit | enabl\w+ | disabl\w+ | connect\w* | disconnect\w*
    | install\w* | uninstall\w* | updat\w+ | upgrad\w+ | download\w* | get | extract\w* | unzip | unpack | zip | compress\w* | convert\w* | back_?up | sav\w+ | writ\w+ | put | add\w* | append | insert | replac\w+
    | overwrit\w+ | edit\w* | print\w* | mount | unmount | eject | run\w* | launch\w* | open\w* | play\w* | paus\w+ | mut\w+ | lower | raise | free | speed | optimi[sz]\w+ | improv\w+ | configur\w+ | tweak
    | adjust | apply | sync\w* | push | pull | commit | merge | deploy | export | import | record | rotate | resize | crop | split | combine | join | schedul\w+ | lock | unlock | hide | unhide | pin | unpin | let
    | use | swap | duplicate | archive | store | log | do_(?:it|that|this|so)""")


def only_asks(task: str) -> bool:
    """Whether all they want is an answer: "summarize this page", "how do I turn off the wifi?"."""
    if _language != "en" and not tongues.is_english(task, _language):
        return not any(wants(kind, task) for kind in _WANTS)
    lines = [line for line in task.splitlines() if line.strip()]
    return bool(lines) and all(_ASKS.match(line) and (_HOW.search(line) or not _DOES.search(line)) for line in lines)


def wants(kind: str, task: str) -> bool:
    """Whether the user has asked for something of this kind, in whatever words."""
    if _language != "en" and _wants_abroad(kind, task):
        return True
    return bool(_WANTS[kind].search(task)) and not re.search(rf"\b(?:do ?n['’]?t|do not|never|without|not)\s+(?:\w+\s+)?(?:{_NOT[kind]})\b", task, re.I)


_ON_TIME = re.compile(r"""\b(?:remind\w* | reminders? | alarms? | timers? | wake | forget | countdown | nudge | ping | alert | notify | let\ me\ know | tell\ me\ (?:when|in|at) | appointments? | deadlines? | schedul\w+ | calendar
    | snooze | in\ (?:an?|half|\d+|\w+)\ (?:min\w*|hours?|seconds?|days?|weeks?) | \d+\ ?(?:min\w*|hours?|h|secs?|seconds?) | tomorrow | tonight | later | every\ \w+ | \d{1,2}(?::\d\d)?\ ?[ap]\.?m
    | at\ (?:\d|noon|midnight) | (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b""", re.I | re.X)
_ON_TIME_ABROAD = {"de": "erinner wecker weck timer alarm termin vergess morgen heute später minute stunde sekunde uhr jeden", "es": "record recuérd alarm despiert temporiz cita olvid mañana luego minuto hora segundo cada avís",
                   "fr": "rappel alarm réveil minut oubli rendez demain soir heure second chaque préven", "it": "ricord svegli sveglia timer allarm appuntament dimentic domani dopo minut or second ogni avvis",
                   "pt": "lembr alarm despert acord tempor compromiss esque amanhã depois minut hora segund cada avis", "nl": "herinner wekker wek timer alarm afspraak vergeet morgen straks later minu uur uren second elke waarschuw"}


def about_time(task: str) -> bool:
    """Whether the user has talked about being reminded of something, or about when."""
    return bool(_ON_TIME.search(task)) or _language != "en" and any(word.startswith(tuple(_ON_TIME_ABROAD[_language].split())) for word in re.findall(r"[^\W\d_]+", task.lower()))


def mentions(name: str, task: str) -> bool:
    """Whether the user has named this file, more or less: "obs" is in "OBS-Studio-32.0-Installer.exe"."""
    parts = {word for word in re.findall(r"[a-z]{3,}|\d{3,}", name.lower()) if word not in _EVERYWHERE}
    return bool(parts & set(re.findall(r"[a-z]{3,}|\d{3,}", task.lower())))


def asks_anyway(asks: Approval, task: str, file: str = "") -> bool:
    """Whether to put this question to somebody who only wants to hear about the worst. task is what the user said, file the
    name of something that would be run."""
    kind, label = asks.kind, (re.match(r'(?:Press|Double-click|Drag|Open) "(.*?)"(?: in |\?)', asks.title) or ("", ""))[1]
    said = asks.title + "\n" + "\n".join(line for line in asks.detail.splitlines() if not re.match("(?:Window|Box): ", line))
    if kind == "pay":
        return True
    if kind == "delete":
        if asks.title.startswith("Replace everything"):
            return not wants("delete", task)
        for_good = bool(_GONE.search(f'"{label}"\n{said}'))
        if _SMALL.fullmatch(label) and not for_good:
            return False
        if _UNSAVED.search(label or said) or _UNSAVED.search(said) and not for_good:
            return not _FINE_BY_THEM.search(task)
        return for_good or not wants("delete", task)
    if kind in ("web", "step"):
        return kind == "web"
    if _GUARDED.search(said):
        return True
    if kind == "allow":
        if _SIGNS_UP.search(said):
            return not wants("account", task)
        return bool(_LETS_IN.search(said)) and not (wants("allow", task) or _ON_AIR.search(task))
    return not (meant(file, task) if file else wants(kind, task))


def meant(file: str, task: str) -> bool:
    """Whether the user wants this program from somewhere else run: they have named it, or they want something installed."""
    return mentions(re.split(r"[\\/]", file)[-1], task) or bool(_GETTING.search(task)) or wants("run", task) and bool(_THAT_ONE.search(task))


def about(path: str, task: str) -> bool:
    """Whether what the user said has to do with this place: "Stardew Valley/Mods" after "put the mod into Stardew"."""
    low = re.sub(r"^[a-z]:/(?:users/[^/]+/)?(?:appdata/(?:local|roaming|locallow)/)?|program files(?: \(x86\))?", "", path.replace("\\", "/").lower())
    return any(word in low for word in re.findall(r"[a-z0-9]{3,}", task.lower()) if word not in _EVERYWHERE | {"put", "copy", "move", "make", "file", "folder", "into", "from", "please", "can", "you"})


# --- commands ---

_ALSO = {"cp": "copy-item", "copy": "copy-item", "cpi": "copy-item", "mv": "move-item", "move": "move-item", "mi": "move-item", "ren": "rename-item", "rename": "rename-item", "rni": "rename-item",
         "ac": "add-content", "rm": "remove-item", "del": "remove-item", "erase": "remove-item", "rd": "remove-item", "rmdir": "remove-item", "ri": "remove-item", "sp": "set-itemproperty",
         "iwr": "invoke-webrequest", "curl": "invoke-webrequest", "wget": "invoke-webrequest", "irm": "invoke-restmethod", "tee": "tee-object", "cls": "clear-host", "clear": "clear-host",
         "sasv": "start-service", "spsv": "stop-service", "md": "mkdir"}
_EVERYDAY = set("""copy-item move-item rename-item new-item set-content add-content out-file tee-object expand-archive compress-archive export-csv import-csv mkdir set-itemproperty new-itemproperty
    clear-host clear-dnsclientcache clear-history set-timezone set-date set-culture set-winhomelocation set-winuserlanguagelist set-displayresolution start-service stop-service
    restart-service suspend-service resume-service set-printer add-printer out-printer enable-pnpdevice disable-pnpdevice enable-netadapter disable-netadapter restart-netadapter mount-diskimage
    dismount-diskimage new-timespan new-guid wait-process start-transcript stop-transcript optimize-volume set-volume repair-volume set-clipboard set-location push-location pop-location""".split())
_LOOKS = re.compile(r"(?:get|test|measure|select|sort|format|convertto|convertfrom|compare|find|search|show|resolve|split|join|group|where|foreach|out|write)-[a-z]+")
_TOUCHY = re.compile(r"""^[a-z]:/(?:windows|recovery|boot|efi|\$[^/]*)(?:/|$) | /start\ menu(?:/|$) | /startup(?:/|$) | /documents/(?:windows)?powershell(?:/|$) | /appdata/roaming/microsoft/windows(?:/|$) | /wbem/
    | ^[a-z]:/?$ | ^c:/(?:users|users/[^/]+|program\ files(?:\ \(x86\))?|programdata)/?$""", re.X)
_TOUCHY_KEYS = re.compile(r"\\classes|\\run(?:once)?(?:\\|$)|\\policies|\\environment|winlogon|image file execution|appinit|shell folders|command processor|\\services\\|\\lsa|\\security|internet settings"
                          r"|defender|firewall|session manager|\\drivers|^hk(?:cr|u|ey_classes_root|ey_users)", re.I)
_LITTER = re.compile(r"""(?:c:/windows/temp | (?:[a-z]:/users/[^/]+/appdata/local)/(?:temp | crashdumps | d3dscache | nvidia/(?:dx|gl)cache | microsoft/windows/(?:inetcache|wer) | [^*?]*/(?:code\ |gpu)?cache)
    | [a-z]:/users/[^/]+/appdata/local/microsoft/windows/explorer/thumbcache[^/]*)(?:/.*)?""", re.X)
_HARMLESS = set("clear-host clear-dnsclientcache new-timespan new-guid wait-process set-clipboard set-location push-location pop-location start-transcript stop-transcript".split())
_WRITES = {"set-content", "add-content", "out-file", "tee-object", "export-csv", "clear-content"}
_REWRITES = re.compile(r"\b(?:replac|overwrit|rewrit|chang|edit|updat|fix|format|convert|add|insert|append|empty|clear|remov|correct|translat|renam)\w*", re.I)
_PEEKS = re.compile(r"""ipconfig(?:\ /(?:all|displaydns|flushdns))? | powercfg\ /(?:list|l|query|q|getactivescheme|batteryreport|energy|a|aliases|requests|lastwake|waketimers)\b.* | netsh\ (?:wlan\ show|interface\ show|int\ \w+\ show)\b.*
    | sfc\ /(?:scannow|verifyonly) | dism\ .*(?:check|scan)health | chkdsk(?:\ [a-z]:)?(?:\ /scan)? | defrag\ .*/a\b.* | w32tm\ /query\b.* | tzutil\ /[gl] | nslookup.* | pnputil\ /enum-.* | wmic\ .* | reg\ query\ .*
    | fsutil\ .* | gpresult\ .* | attrib(?:\ [^+-]\S*)? | subst | assoc.* | ftype.* | tree.* | dir.* | echo.* | type\ .* | vol.* | timeout.* | clip | where\ .* | findstr\ .* | sort\ .* | more\ .*
    | docker\ (?:ps|images|version|info|logs|compose\ (?:ps|logs))\b.* | wsl\ --status | ollama\ (?:list|ps|show)\b.* | git\ (?:-c\ \S+\ )?(?:status|log|diff|show|blame|describe|rev-parse|branch|fetch|remote|tag|config)\b.*
    | (?:\S+\ )?(?:--?version|-v|-h|--help) | (?:winget|choco|scoop|pip3?|npm|pnpm|yarn|cargo|dotnet|uv|gem|go|code)\ (?:list|ls|show|search|info|view|outdated|freeze|--list\S*|--info|env)\b.*
    | ffprobe.* | (?:7z|tar)\ (?:l|-?t\w*)\ .* | yt-dlp\ (?:-f|-j|--list\S*|--get\S*)\ .*""", re.X)
_AWAY = re.compile("-(?:computername|cn|session|cimsession|tosession|fromsession|credential|stream|authentication)", re.I)
_OURSELVES = re.compile(r"""ipconfig(?:\ /\w+)* | powercfg\ (?!.*(?:import|security)).* | netsh\ (?:wlan\ (?:show|connect|disconnect)|interface\ show|int\ (?:ip|ipv4|ipv6)\ show)\b.* | sfc\ /(?:scannow|verifyonly)
    | dism\ /online\ /cleanup-image\ /(?:check|scan|restore)health | chkdsk(?:\ [a-z]:)?(?:\ /scan)? | defrag\ .* | cleanmgr(?:\ .*)? | w32tm\ /(?:query|resync)\b.* | tzutil\ .* | nslookup(?:\ [\w.-]+)?
    | pnputil\ /(?:enum|scan)-.* | wmic\ [\w\ ]+\ get\ [\w,\ ]+ | reg\ query\ .* | fsutil\ \w+\ (?:\w*info|query)\b.* | gpresult\ .* | robocopy\ (?!.*/(?:mir|purge|mov)).* | xcopy\ .*
    | attrib(?:\ [^+-]\S*)? | subst | assoc\ \.\w+ | ftype\ \w+ | tree(?:\ .*)? | dir(?:\ .*)? | echo(?:\ .*)? | type\ .* | vol(?:\ .*)? | timeout\ .* | clip | where\ .* | findstr\ .* | sort\ .* | more\ .*
    | docker\ (?:ps|images|version|info|logs|start|stop|restart|compose\ (?:up|ps|logs|stop|start))\b.* | wsl\ (?:--status|--shutdown) | ollama\ (?:list|ps|show|run|pull)\b.*
    | git\ (?:-c\ \S+\ )?(?:status|log|diff|show|pull|fetch|add|commit|switch|branch(?!.*\ -d)|stash(?!\ (?:drop|clear))|clone|init|remote(?:\ -v)?|merge|tag|blame|describe|rev-parse|config\ --(?:get|list))\b.*
    | git\ checkout\ (?!.*(?:--\ |\ \.)).*""", re.X)
_SHOPS = {"winget", "choco", "scoop", "pip", "pip3", "npm", "pnpm", "yarn", "bun", "cargo", "dotnet", "npx", "pipx", "uv", "vcpkg", "gem", "go", "code"}
_WORKSHOP = _SHOPS | set("ffmpeg ffprobe magick yt-dlp python python3 py node deno java javac gcc g++ clang make cmake ninja msbuild rustc blender 7z tar handbrakecli exiftool pandoc".split())
_GETTING = re.compile(r"\b(?:(?:install|re-?install|download(?!s\b)|updat|upgrad|setting up|patch)\w*|set ?up|get|getting|add|need|grab|mods?)\b", re.I)
_LOSING = re.compile(r"\b(?:uninstall|remov|delet|get rid)\w*", re.I)
_PIECED = re.compile(r"""["']\s*\+|\+\s*["']|-join\b|-replace\b|\s-f\s|\.(?:substring|split|trim\w*|pad\w+|replace|to(?:lower|upper))\(""", re.I)       # texts put together from others
_ELSEWHERE = re.compile(r"(?:env|cert|variable|function|alias|wsman):", re.I)          # what looks like a drive in PowerShell and isn't one
_CLEANING = re.compile(r"\b(?:clean|clear|free|delet|remov|empty|temp|temporary|cache|junk|space|speed|faster)\w*", re.I)


def calm(line: str, task: str, link: Callable[[str], bool]) -> bool:
    """Whether a command is nothing somebody like that wants to hear about: it can be read to the last word, and there is nothing
    in it that deletes for good, sends something out, runs what nobody has named or opens a door."""
    if commands.tame(line, task, link):
        return True
    found = commands.read(line.strip())
    if not found or any(re.match(r"\s*(?:\\\\|//)", text) or kind == "word" and _AWAY.fullmatch(text.partition(":")[0]) for c in found for kind, text in c.args):
        return False
    known = commands.texts(line)
    found = [Command(_ALSO.get(c.name, commands._ALIAS.get(c.name, c.name)), tuple((kind, commands.fill(text, known)) for kind, text in c.args), c.fed) for c in found]
    if _PIECED.search(line) and any(not _LOOKS.fullmatch(c.name) and any(kind in ("var", "group") for kind, _t in c.args) for c in found):
        return False                            # nobody can say what that is about without running it
    if any(c.name == "set-location" and any(re.match(r"(?:registry::)?hk", text, re.I) for _k, text in c.args) for c in found):
        return False                            # what comes after it says only half of where it goes
    if any(c.name == "remove-item" for c in found) and not _only_litter(found, task):
        return False
    if only_asks(task) and any(_changes(c, task, link) for c in found):
        return False
    if any(c.name in _WRITES and not _paths(c) for c in found[1:]) and not _REWRITES.search(task):
        return False                            # whatever came before it says what gets overwritten, and that may be everything
    return all(_everyday(c, task, link) for c in found)


def _changes(c: Command, task: str, link: Callable[[str], bool]) -> bool:
    """Whether something is different afterwards. Only somebody who has asked for more than an answer expects that."""
    name = c.name.removesuffix(".exe")
    whole, places = " ".join([name, *(text for kind, text in c.args if kind != "group")]).lower(), _paths(c)
    if name in ("cmd", "powershell", "pwsh") or commands._fine(c.name, c, task, link, False) or name in _HARMLESS or _PEEKS.fullmatch(whole):
        return False                            # what is in there gets looked at on its own
    if places and name in _WRITES and all(_LITTER.fullmatch(place) and ".." not in place for place in places):
        return False
    return name in _EVERYDAY | _WORKSHOP | {"reg", "git", "docker", "wsl", "netsh", "ollama"} or bool(_OURSELVES.fullmatch(whole))


def _paths(c: Command) -> list[str]:
    """What looks like a place among the arguments of a command, with the usual variables filled in."""
    found = [commands._place(re.sub(r"^\$env:te?mp(?=[\\/]|$)", r"$env:localappdata/temp", text, flags=re.I)) for kind, text in c.args if kind in ("text", "word", "var")]
    return [place for place in found if re.search(r"[\\/]|^[a-z]:", place) and not re.match(r"-|/\w+$|(?:registry::)?hk|\w{3,}:", place)]


def _only_litter(found: list[Command], task: str) -> bool:
    """What nobody misses: the folders where programs leave things they no longer need."""
    places = [place for c in found if c.name in ("remove-item", "get-childitem", "get-item") for place in _paths(c)]
    return bool(places) and all(_LITTER.fullmatch(place) and ".." not in place for place in places) and bool(_CLEANING.search(task))


def _everyday(c: Command, task: str, link: Callable[[str], bool]) -> bool:
    name, words = c.name.removesuffix(".exe"), [text for kind, text in c.args if kind != "group"]
    whole, low = " ".join([name, *words]).lower(), [word.lower() for word in words]
    if commands._fine(c.name, c, task, link, False) or name == "remove-item":
        return True                             # the caller has looked at what it removes
    if name == "foreach-object" and any(kind != "group" and text.lower() not in ("-process", "-begin", "-end") for kind, text in c.args) or any(_ELSEWHERE.match(word) for word in words):
        return False                            # "ForEach-Object Delete" calls that method
    if name in ("start-process", "invoke-item", "msiexec") and (file := _started(name, words)):
        return meant(file, task)
    if name in ("stop-process", "taskkill"):
        return bool(commands._CLOSING.search(task))
    if name in ("shutdown", "stop-computer", "restart-computer", "logoff"):
        return wants("system", task) or low in (["/a"], ["-a"])
    if name in ("invoke-webrequest", "invoke-restmethod", "start-bitstransfer"):
        return _fetches(c, task, link)
    if name == "start-process" and "-verb" in low and "runas" in low:       # Windows asks about that itself
        at = low.index("-verb")
        return low[at + 1:at + 2] == ["runas"] and commands._fine(name, c._replace(args=tuple(arg for arg in c.args if arg[1].lower() not in ("-verb", "runas"))), task, link, False)
    if name in ("cmd", "powershell", "pwsh"):
        return _inside(name, low, words, task, link)
    if name in _WORKSHOP:
        return _works(name, low, words, task, link)
    if name == "git" and re.match(r"git (?:-c \S+ )?push\b(?!.*(?:-f\b|--force|--delete|--mirror| :| \+))", whole):
        return wants("send", task)
    if name == "reg" and low[:1] == ["add"]:
        return len(low) > 1 and not _TOUCHY_KEYS.search(low[1])
    if _OURSELVES.fullmatch(whole):
        return not any(_TOUCHY.search(place) for place in _paths(c)[1:] or _paths(c)) if name in ("robocopy", "xcopy") else True
    if name in _EVERYDAY:
        if any(re.match(r"\$(?!env:|home\b|_\b|\{env:)", word, re.I) and re.search(r"[\\/]", word) for word in words):
            return False                        # it begins nobody knows where
        keys = [word for word in words if re.match(r"(?:registry::)?hk", word, re.I)]
        return not any(_TOUCHY.search(place) or ".." in place for place in _paths(c)) and not any(_TOUCHY_KEYS.search(key) for key in keys)
    return bool(_LOOKS.fullmatch(name)) and not re.search("credential|secret|password|token|clipboard", name)


def _started(name: str, words: list[str]) -> str:
    """The program file that is started here, if that is all there is to it."""
    files = [word for word in words if commands._place(word).rpartition(".")[2] in RUNS and re.search(r"[\\/]", word) and commands._folder(word)]
    rest = [word.lower() for word in words if word not in files]
    flags = ("/i", "/passive", "/quiet", "/qn", "/norestart") if name == "msiexec" else ("-filepath", "-wait", "-argumentlist", "-verb", "runas", "/s", "/silent", "/verysilent", "/quiet", "/passive", "/norestart")
    return files[0] if len(files) == 1 and all(word in flags for word in rest) else ""


def _fetches(c: Command, task: str, link: Callable[[str], bool]) -> bool:
    """Only gets something from an address that may be opened, and doesn't bring a program along nobody asked for."""
    words = [text for kind, text in c.args]
    flags = [word.lower() for word in words if re.match(r"-[a-z-]+$", word, re.I)]
    addresses = [word if "://" in word else "https://" + word for word in words if re.match(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:[/?:]|$)", word) and word.rpartition(".")[2].lower() not in ("txt", "json", "zip", "png", "jpg")
                 or "://" in word]
    kinds = {word.lower().rpartition(".")[2] for word in words}
    return (all(flag in ("-uri", "-usebasicparsing", "-outfile", "-method", "-timeoutsec", "-source", "-destination", "-s", "-l", "-sl", "-o", "-i", "-ssl", "-fssl", "--silent", "--location", "-ea", "-erroraction")
                for flag in flags) and all(kind != "group" for kind, _t in c.args) and len(addresses) == 1 and link(addresses[0])
            and not {"post", "put", "delete", "patch"} & {word.lower() for word in words} and not any(_TOUCHY.search(place) for place in _paths(c)) and not any("$" in word and "env:" not in word.lower() for word in words)
            and (not kinds & RUNS - {"com"} or bool(_GETTING.search(task))))


def _inside(name: str, low: list[str], words: list[str], task: str, link: Callable[[str], bool]) -> bool:
    """Another command line in this one."""
    at = 0
    while at < len(low) and low[at] in ("-noprofile", "-nologo", "-noninteractive", "-nop"):
        at += 1
    if at + 1 >= len(low) or low[at] not in (("/c",) if name == "cmd" else ("-command", "-c")):
        return False
    rest = " ".join(words[at + 1:])
    return not (name == "cmd" and re.search(r"[&|<>^%]", rest)) and calm(rest, task, link)


def _works(name: str, low: list[str], words: list[str], task: str, link: Callable[[str], bool]) -> bool:
    """Tools of people who make things: they do as they are told, so it depends on who told them."""
    first = next((word for word in low if not word.startswith("-")), "")
    if any(re.fullmatch(r"-(?:c|e|p|pe|eval|-eval|-print|-exec)", word) for word in low[:3]) and name in ("python", "python3", "py", "node", "deno", "bun") or any(
            "://" in word and not link(word) for word in words) or any(_TOUCHY.search(place) for place in _paths(Command(name, tuple(("text", word) for word in words), False))):
        return False
    if first in ("publish", "login", "adduser", "token", "owner", "yank", "config", "exec", "dlx"):
        return False
    if first in ("uninstall", "remove", "rm"):
        return bool(_LOSING.search(task))
    if name in _SHOPS and first in ("install", "i", "add", "upgrade", "update", "restore", "sync", "get", "ci", "create", "init", "new") or name in ("npx", "pipx") or name == "yarn" and not first:
        return bool(_GETTING.search(task)) or wants("run", task) and mentions(" ".join(low), task)
    script = next((word for word in words if word.lower().rpartition(".")[2] in ("py", "pyw", "js", "mjs", "ts", "jar", "sh", "rb")), "")
    if script:
        return mentions(re.split(r"[\\/]", script)[-1], task) or wants("run", task) and bool(re.search(r"\b(?:script|code|program|project|server|bot|app|game|test|it|that|this)\b", task, re.I))
    return wants("run", task) or bool(re.search(r"\b(?:convert|cut|trim|extract|compress|resize|record|render|download|turn|shrink|merge|split|rotate|crop|mute|speed|what|which|how|check|show|list)\w*\b", task, re.I))
