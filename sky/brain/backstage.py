"""The other half of the safety gate: what happens without the interface. Files, commands, settings, links into programs.

The rule is the same as in judge.py. Plain code decides, never the model. What the user asked for and what can be undone
just happens; what throws something away, sends it out, installs something, or can't be understood gets asked about. Lists
of what is never done only catch the worst, because everything else is shown to the user in full before it happens.
"""
from __future__ import annotations

import re
from urllib.parse import unquote

from ..contracts import Approval, Facts
from . import commands, sites, worth
from .actions import Arrange, File, OpenUrl, Run, Set, clean, describe
from .commands import FINE, PAGES, RUNS
from .numbers import card_in, shown, ssn_in

COMMAND = 4000          # a command is always shown from the first to the last character; actions.py takes none longer


def refusal(action: Set | Arrange | File | Run | OpenUrl, facts: Facts) -> str:
    """Why this is never done, or ""."""
    if isinstance(action, OpenUrl):
        return _bad_link(action.url)
    if isinstance(action, Run):
        return _bad_command(action.command, facts)
    if isinstance(action, File):
        if no := _bad_place(action, facts):
            return no
        text = action.to if action.how in ("write", "append") else ""
    else:
        text = action.to if isinstance(action, Set) and action.what == "clipboard" else ""
    if card_in(text) or ssn_in(text, ""):
        return "That looks like a payment card or social security number, and I never write those down. The user has to do it."
    return ""


def approval(action: Set | Arrange | File | Run | OpenUrl, facts: Facts, task: str) -> Approval | None:
    """What to ask the user first, or None when it is harmless."""
    if isinstance(action, OpenUrl):
        return _link(action.url, facts, task)
    if isinstance(action, Run):
        return _command(action.command, task)
    if isinstance(action, File):
        return _file(action, facts, task)
    if isinstance(action, Set) and action.what == "power" and not (action.to == "lock" or action.to == "sleep" and _NAPS.search(task)):
        title, detail, yes = {
            "sleep": ("Put the PC to sleep?", "I can't do anything until you wake it up.", "Sleep"),
            "restart": ("Restart the PC?", "Everything gets closed. What isn't saved is lost.", "Restart"),
            "off": ("Shut down the PC?", "Everything gets closed. What isn't saved is lost.", "Shut down")}[action.to]
        return Approval(title, detail, yes, "system")
    return None


def matters(asks: Approval, action: Set | Arrange | File | Run | OpenUrl, facts: Facts, task: str) -> bool:
    """Whether to put this question to somebody who only wants to hear about the worst."""
    if isinstance(action, Run):
        return not worth.calm(action.command, task, lambda link: opens(link, task, True))
    if isinstance(action, File):
        path = facts.paths[0] if facts.paths else ""
        if action.how == "open":
            return worth.asks_anyway(asks, task, path)
        if action.how == "trash":
            return not worth.wants("delete", task)
        # What was there before goes to the Recycle Bin. Where programs keep their things only what the user talked about gets changed.
        return asks.kind != "delete" and action.how != "read" and not worth.about(facts.target or path, task)
    return not (isinstance(action, OpenUrl) and asks.kind == "web") and worth.asks_anyway(asks, task)


_NAPS = re.compile(r"\b(?:sle+p\w*|stand ?by|suspend|nap|snooze|night|bed)\b", re.I)


def step(action: Set | Arrange | File | Run | OpenUrl) -> Approval | None:
    """For people who want to see every step first. Just looking needs no yes from them either."""
    if isinstance(action, File) and action.how in ("list", "find"):
        return None
    detail = {File: lambda: f"{action.path}\n{shown(action.to)}".strip(), Run: lambda: shown(action.command, COMMAND),
              Set: lambda: shown(action.to), OpenUrl: lambda: shown(action.url)}.get(type(action), lambda: "")()
    return Approval(f"{describe(action, room=80)}?", detail, "Go ahead", "step")


# --- files ---

_DENS = set(""".ssh .aws .azure .gnupg .kube .docker .claude .password-store .1password 1password bitwarden keepass keepassxc
    lastpass dashlane nordpass electrum exodus atomic ledger trezor metamask keystore tdata""".split()) | {"ledger live", "trezor suite"}
_KEYS = re.compile(r"""^(?:
      \.env(?:\..+)? | \.?_?netrc | \.npmrc | \.pypirc | \.git-credentials | \.pgpass | \.claude\.json | \.boto | \.s3cfg
    | id_(?:rsa|dsa|ecdsa|ed25519)\b.* | .+\.(?:pem|key|pfx|p12|ppk|kdbx?|opvault|agilekeychain|1pux|jks|keystore|ovpn|asc|gpg|wallet)
    | (?:.*[ ._-])?credentials?(?:\..+)? | logins?\.json | login\ data.* | web\ data.* | cookies(?:[.-].+)? | key[34]\.db | cert9\.db | local\ state
    | wallet.*\.dat | ntuser\.dat.* | sam | security | ssfn\d* | loginusers\.vdf | consolehost_history\.txt )$""", re.X)
_TELLTALE = re.compile(r"""passwor[dt] | passwd | kennwort | mot\ de\ passe | contrase[nñ]a | seed[\ ._-]?phrase | ^(?:secrets? | logins? | pins?)(?:\.|$)
    | (?:recovery | backup | 2fa | api | private | secret | access)[\ ._-]?(?:codes? | keys? | phrases? | tokens?)\b""", re.X)
_CODE = set("py pyi js jsx ts tsx html htm css scss cs java kt go rs swift c h cpp hpp php rb lua vue svelte sql unity prefab shader".split())
_HOARDS = re.compile(r"""/appdata/(?:local|roaming|locallow)/(?:
      microsoft/(?:credentials|protect|vault|crypto|systemcertificates|tokenbroker|identitycache|oneauth|edge)
    | google/chrome | bravesoftware | chromium | vivaldi | opera\ software | mozilla | discord\w* | slack | telegram\ desktop | signal
    | whatsapp | anthropic\w* | claude\w* | github\ cli | gcloud | npm-cache/_auth)(?:/|$)
    | /windows/system32/config(?:/|$) | /\.config/(?:gh|gcloud|rclone|op)(?:/|$) | /steam/config(?:/|$)""", re.X)
_WINDOWS = re.compile(r"^[a-z]:(?:/(?:windows|programdata|recovery|boot|efi|perflogs|\$[^/]*|system volume information|[^/]*\.sys|bootmgr)(?:/.*)?"
                      r"|/users|/program files(?: \(x86\))?)?$")
_STARTS_ITSELF = re.compile(r"/start menu(?:/|$)|/startup(?:/|$)|/documents/(?:windows)?powershell(?:/|$)|/appdata/roaming/microsoft/windows/|/wbem/")


def _low(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").lower()


def _within(path: str, folders: tuple[str, ...]) -> bool:
    return any(_low(path).startswith(_low(folder) + "/") for folder in folders if folder)


def _holds(path: str, folders: tuple[str, ...], itself: bool) -> bool:
    """Whether one of these folders is inside this one, or this one itself if that counts."""
    return any((_low(folder) + "/").startswith(_low(path) + "/") and (itself or _low(folder) != _low(path)) for folder in folders if folder)


def _kind(path: str) -> str:
    found = re.search(r"\.([^./ ]{1,20})$", _low(path))
    return found[1] if found else ""


def _private(path: str) -> bool:
    """Whether what is there opens doors: keys, saved logins, wallets, lists of passwords."""
    parts = _low(path).split("/")
    return (any(part in _DENS for part in parts) or bool(_KEYS.match(parts[-1]) or _HOARDS.search(_low(path)))
            or bool(_TELLTALE.search(parts[-1])) and _kind(path) not in _CODE)      # login.html is only a page


def _bad_place(a: File, facts: Facts) -> str:
    everything = [*facts.paths, *([facts.target] if facts.target else [])]
    if any(_private(path) for path in everything):
        return "That is a place for passwords, keys or logins, and I stay out of those. The user has to do this part."
    if any(_low(path) == _low(own) or _within(path, (own,)) for path in everything for own in facts.ours):
        return "That is my own folder, and I leave it alone."
    changed = {"copy": [facts.target], "move": everything, "read": [], "list": [], "find": [], "open": []}.get(a.how, everything)
    if any(_WINDOWS.match(_low(path)) for path in changed):
        return "That belongs to Windows, and I don't change anything there."
    if any(_STARTS_ITSELF.search(_low(path) + "/") for path in changed):
        return "What lies there starts by itself or shows up in the Start menu, so I don't change anything there."
    if a.how in ("move", "trash", "copy") and any(_holds(path, facts.own + facts.ours, a.how != "copy") for path in facts.paths):
        return "That is one of the big folders everything else is in. I don't touch those as a whole."
    return ""


_SETTINGS = {"ini", "cfg", "conf", "log", "txt", "md"}        # what games and programs write down in plain words
_WRITTEN = {"py", "pyw", "js", "sh", "rb", "pl", "ahk"}        # programs people write themselves


def _file(a: File, facts: Facts, task: str) -> Approval | None:
    path = facts.paths[0] if facts.paths else ""
    name, kind = clean(path.rsplit("/", 1)[-1], 40), _kind(path)
    if a.how in ("list", "find"):
        return None
    if a.how == "read":
        return Approval(f'Read "{name}"?', f"It belongs to a program and may say things that aren't meant for others.\n{path}", "Read it",
                        "allow") if "/appdata/" in _low(path) + "/" and kind not in _SETTINGS else None
    if a.how == "open":
        if facts.folder or kind in FINE | PAGES or commands.starts(path, task):
            return None
        fresh = re.search(r"/(?:downloads|temp|tmp)/", _low(path))
        if kind and kind not in RUNS and not fresh:
            return None                     # Windows knows what to open it with, or asks
        why = ("This is a program, or something that acts like one." if kind in RUNS else "I don't know what this kind of file does when it is opened.")
        return Approval(f'Open "{name}"?', f"{why}\n{path}", "Open it", "run")
    if a.how == "trash":
        return Approval(f'Throw away "{name}"?' if len(facts.paths) == 1 else f"Throw away these {len(facts.paths)} things?",
                        ("It goes" if len(facts.paths) == 1 else "They go") + f" to the Recycle Bin.\n{_names(facts)}", "Throw it away" if len(facts.paths) == 1
                        else "Throw them away", "delete")
    if a.how == "write" and facts.exists and (facts.size > 300 and len(a.to) * 2 < facts.size or not _free(path, facts)):
        return Approval(f'Replace "{name}"?', f"{path}\nWhat is in it now goes to the Recycle Bin.\n\nThis takes its place:\n{shown(a.to) or 'nothing'}",
                        "Replace it", "delete")
    if a.how in ("write", "append", "folder"):
        if a.how != "folder" and kind in RUNS and not (kind in _WRITTEN and _at_home(path, facts) or _mentions(task, name, kind)):
            return Approval(f'Write "{name}"?', f"This kind of file does something when it is opened. Until then it just lies there.\n{path}\n\n{shown(a.to)}",
                            "Write it", "run")
        if _free(path, facts):
            return None
        text = f"\n\n{shown(a.to)}" if a.to else ""
        return Approval(f'{"Make the folder" if a.how == "folder" else "Write"} "{name}"?', f"Programs keep their own things there.\n{path}{text}", "Do it", "step")
    # copy and move
    verb, target = a.how.capitalize(), facts.target
    single = len(facts.paths) == 1
    fine = "/appdata/" not in _low(path) + "/" if a.how == "copy" else all(_free(each, facts) for each in facts.paths)
    if fine and _free(target, facts) and not (single and _kind(target) in RUNS and kind != _kind(target)):
        return None                         # nothing is ever replaced on the way, so it can be undone
    return Approval(f'{verb} "{name}"?' if single else f"{verb} these {len(facts.paths)} things?", f"{_names(facts)}\n\nTo: {target}",
                    f"{verb} it" if single else f"{verb} them", "step")


def _at_home(path: str, facts: Facts) -> bool:
    """In the user's own folders, and not in one of the hidden ones programs keep their settings in."""
    return any(_within(path, (own,)) and not re.search(r"/\.", _low(path)[len(_low(own)):]) for own in facts.own)


_TAKEN = re.compile(r"^[a-z]:/(?:windows|program files(?: \(x86\))?|programdata|recovery|boot|efi|perflogs|\$[^/]*)(?:/|$)|/appdata(?:/|$)|/\.|^(?![a-z]:/)|/start menu/|/startup/")


def _free(path: str, facts: Facts) -> bool:
    """A place where people keep their own things: their folders, other drives. Not where Windows and programs keep theirs."""
    return _at_home(path, facts) or not _TAKEN.search(_low(path))


def _mentions(task: str, name: str, kind: str) -> bool:
    """Whether the user asked for just this file, or for a script of this kind."""
    kinds = {"bat": "batch|bat|cmd|script", "cmd": "batch|bat|cmd|script", "ps1": "powershell|ps1|script", "vbs": "vbs|script", "url": "shortcut|link", "reg": "registry|reg"}
    return bool(re.search(rf"\b(?:{kinds.get(kind, re.escape(kind))})\b", task, re.I)) or name.lower() in task.lower()


def _names(facts: Facts) -> str:
    if len(facts.paths) == 1:
        return facts.paths[0]
    folder = facts.paths[0].rsplit("/", 1)[0]
    return f"In {folder}:\n" + "\n".join(shown(path.rsplit("/", 1)[-1], 200) for path in facts.paths)


# --- commands ---

_NEVER = tuple((re.compile(pattern, re.I | re.X), why) for pattern, why in (
    (r"""(?:^|\s)-e(?:nc|ncod\w*|c)?\s+[a-z0-9+/=]{16,} | frombase64 | \[(?:system\.)?(?:char|convert)\] | -f\s*'\w'\s*,\s*'\w'""",
     "Part of it is written so that one can't see what it does."),
    (r"""\biex\b | invoke-expression | \bmshta\b | regsvr32 | \brundll32\b | certutil | bitsadmin | installutil | \bcmstp\b | \b[wc]script\b
     | add-type | reflection | downloadstring | scriptblock\]?::create | \bmsiexec\b.*https?:""", "It runs something nobody has looked at."),
    (r"""mppreference | windefend | securityhealth | defender | advfirewall | netfirewall | enablelua | smartscreen | \bamsi | bcdedit | vssadmin
     | wbadmin | reagentc | set-executionpolicy | secedit | auditpol | clear-eventlog | wevtutil\s+cl | tamperprotection | bitlocker""",
     "It would weaken what protects this PC."),
    (r"""format-volume | clear-disk | initialize-disk | remove-partition | diskpart | \bformat(?:\.com)?\s+[a-z]: | cipher\s.*/w | sdelete
     | (?:remove-item|\brm\b|\bdel\b|\brd\b|\brmdir\b|\bri\b|\berase\b)[^|;]*?\s["']?(?:[a-z]:[\\/]?(?:\*(?:\.\*)?)?|~|\$home|\$env:(?:userprofile|systemroot|windir|systemdrive)
     |[a-z]:[\\/](?:windows|users|program\ files[^\\/"']*|programdata)(?:[\\/][^\\/\s"']*)?)[\\/]?\*?["']?(?:\s|$)""", "It would wipe far too much."),
    (r"""scheduledtask | schtasks | new-service | set-service | \bsc(?:\.exe)?\s+(?:create|config|delete) | currentversion[\\/]+run | [\\/]startup\b
     | shell:startup | __eventfilter | wmievent | profile\.ps1 | \$profile | winlogon""", "It would make something start by itself from now on."),
    (r"""cmdkey | vaultcmd | get-credential | mimikatz | sekurlsa | \blsass | securestring | key\s*=\s*clear | dpapi | protecteddata
     | get-clipboard | consolehost_history""", "It reaches for passwords or keys."),
    (r"""\bnet1?(?:\.exe)?\s+(?:user|localgroup) | localuser | localgroupmember | psremoting | \bwinrm | fdenytsconnections | enter-pssession | new-pssession
     | \bnetsh\b.*portproxy | trustedhosts""", "It would let somebody else in."),
))
_GONE = re.compile(r"""\b(?:remove-\w+|rm|del|erase|rd|rmdir|ri|clear-\w+|uninstall-\w+|format-\w+(?<!table)(?<!list)(?<!wide)(?<!custom)(?<!hex))\b""", re.I)


def _bad_command(command: str, facts: Facts) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"`(.)", r"\1", command.replace("^", "")))      # `i`e`x is iex
    for pattern, why in _NEVER:
        if pattern.search(text):
            return f"{why} The user has to do that without me."
    paths = re.findall(r"""["']([^"']+)["']|(\S+)""", text)
    if any(_private(word.strip("(),;")) for pair in paths for word in pair if re.search(r"[\\/.]", word)):
        return "It reaches for a place where passwords, keys or logins are kept. The user has to do that without me."
    if any(re.search(re.escape(_low(own)) + r"""(?=/|["';|)]|\s*$|\s+-)""", _low(text)) for own in facts.ours if own) or commands.reaches(text, facts.ours) or re.search(r"\bsky[\\/]+(?:data|app)\b", text, re.I):
        return "That is my own folder, and I leave it alone."
    if card_in(text) or ssn_in(text, ""):
        return "There is a payment card or social security number in it. The user has to do that without me."
    return ""


def _command(command: str, task: str) -> Approval | None:
    if commands.tame(command, task, lambda link: opens(link, task)):
        return None
    gone = _GONE.search(command)
    notes = ["It removes something, and not into the Recycle Bin."] if gone else []
    if re.search(r"runas\b", command, re.I):
        notes.append("Windows will also ask whether it may run as administrator.")
    if re.search(r"https?:|\\\\\w|\bwget\b|\bcurl\b|\biwr\b|\birm\b|invoke-(?:web|rest)|ftp", command, re.I):
        notes.append("It talks to another computer.")
    return Approval("Run this command?", "\n".join(filter(None, [" ".join(notes), shown(command, COMMAND)])), "Run it", "delete" if gone else "run")


def numbers_in(link: str) -> str:
    """Why an address must not be used at all, or ""."""
    return "There is a card or social security number in that address." if card_in(unquote(link)) or ssn_in(unquote(link), "") else ""


def opens(link: str, task: str, easy: bool = False) -> bool:
    """Whether an address in a command may be opened without a question. The same rules as without the command."""
    if re.match(r"https?:", link, re.I):
        return not (numbers_in(link) or sites.doubts(link, task, easy))
    return not _bad_link(link) and _link(link, Facts(), task) is None


# --- links into programs ---

_SHOWS = {      # links that only show something, or start what is installed already. The rest of the link has to fit
    "spotify": r"(?!.*(?:logout|app-settings)).*",
    "steam": r"//(?:rungameid|run|launch)/\d+(?:/dialog)?/?|//(?:nav|open|store|url)/[\w/.%:-]*",
    "ms-settings": r"[\w-]*(?:\?[\w=&%.-]*)?",
    "discord": r"(?://)?(?:-/)?(?:(?:channels|settings|users)/)?[\w/@-]*",
    "com.epicgames.launcher": r"//(?:apps/[\w%:.-]+\?action=launch(?:&silent=(?:true|false))?|store/[\w/%.-]*)?",
    "mailto": r"(?!.*attach).*",
    "ms-windows-store": r"(?://)?(?:home|pdp|search|browse|navigatetopage|library|downloadsandupdates)?/?(?:\?[^#]*)?",
    "obsidian": r"//(?:open|search)\?.*",
    "slack": r"//(?:open|channel|user)?/?(?:\?.*)?",
    "vscode": r"//file/.*",
    "whatsapp": r"//send/?\?.*",
    "tg": r"//resolve\?domain=\w+(?:&post=\d+)?",
    "onenote": "", "ms-clock": r"[\w/]*", "ms-photos": "", "ms-paint": "", "calculator": "", "ms-calculator": "", "ms-screenclip": "",
    "ms-screensketch": "", "ms-people": "", "ms-to-do": "", "outlookcal": "", "outlookmail": "", "xbox": "", "ms-gamebar": "",
    "bingweather": "", "bingmaps": r"\??[\w=&%.,~+-]*"}
_CALLS = {"tel", "callto", "sip", "sips", "facetime", "skype", "zoommtg", "zoomus", "msteams", "ms-teams", "webexteams", "gotomeeting", "im"}
_BAD = re.compile(r"""file|javascript|vbscript|data|about|blob|res|resource|view-source|chrome.*|edge|brave|jar|mk|ms-its|its|mhtml|hcp|mshelp|help
    |ldap|shell|search|search-ms|ms-msdt|ms-officecmd|ms-appinstaller|ms-cxh.*|ms-quick-assist|ms-contact-support|ms-remotedesktop.*|ms-rd|ms-avd|rdp|vnc
    |anydesk|teamviewer.*|tvcontrol.*|rustdesk|screenconnect.*|connectwise.*|logmein.*|ssh|telnet|sftp|wsl|cmd|powershell|ms-virtualtouchpad
    |ms-installer|ms-search|wscript|windowsdefender|ms-gamingoverlay-.*""", re.X)


def scheme(link: str) -> str:
    return link.partition(":")[0].strip().lower()


def _bad_link(link: str) -> str:
    kind = scheme(link)
    if _BAD.fullmatch(kind):
        return f"I don't open {kind}: links, because they can run programs, hand this PC to somebody else or show what is on it."
    if card_in(link) or ssn_in(link, ""):
        return "There is a card or social security number in that link, so I won't open it."
    return ""


def _link(link: str, facts: Facts, task: str) -> Approval | None:
    kind, _, rest = link.partition(":")
    kind, fits = kind.lower(), _SHOWS.get(scheme(link))
    if kind in _CALLS:
        return Approval(f"Call or join with {facts.opens_with or 'this link'}?", shown(link), "Go ahead", "send")
    if fits is not None and re.fullmatch(fits, rest, re.I | re.S) and (len(link) < 500 or kind in ("mailto", "whatsapp")) or link in task:
        return None
    if not rest.strip("/") and (facts.opens_with or fits is not None):
        return None                         # only opens the program
    what = next((risk for word, risk in (("uninstall", "delete"), ("install", "install"), ("purchase", "pay"), ("buy", "pay")) if word in rest.lower()), "web")
    return Approval(f"Open this in {facts.opens_with or 'its program'}?", shown(link, 1500), "Open it", what)
