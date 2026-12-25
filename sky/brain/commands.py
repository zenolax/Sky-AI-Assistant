"""PowerShell commands that may run without a question: they look something up, open something or close what the user wants closed.

A command line can only make something happen through a word in the place of a command, through & or ., or through a method of an
object. So this reads a command roughly like PowerShell does, finds every one of those, and wants to know each of them. Anything it
can't read or doesn't know counts as no, and then the user gets to see the command first.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from fnmatch import fnmatchcase
from typing import NamedTuple

# --- reading ---

_TOKEN = re.compile(r"""
    (?P<space>[\ \t\r]+)
  | (?P<mute>(?:[2-6*]?>\ ?\$null|2>&1)(?=[\s;|)}]|$))
  | (?P<end>;|\n|&&|\|\|)
  | (?P<pipe>\|)
  | (?P<call>&)
  | (?P<hash>@\{)
  | (?P<open>[@$]?\()
  | (?P<block>\{)
  | (?P<close>[)}])
  | "(?P<double>(?:[^"`$]|\$(?:env:)?\w+|\$\{env:programfiles\(x86\)\}|\$\(\$\w+(?:\.\w+)*\)|\$(?=["\s\\/.,]))*)"
  | '(?P<single>[^'`]*)'
  | (?P<static>\[(?:system\.)?[\w.]+\]::\w+\(?)
  | (?P<cast>\[(?:system\.)?\w+(?:\[\])?\])
  | (?P<member>(?<=[\w)}\]"'])\.\w+\(?)
  | (?P<index>(?<=[\w)}\]])\[-?\d+\])
  | (?P<path>\$(?:env:\w+|\{env:programfiles\(x86\)\}|home)[\\/][^\s;|&(){}"'`$<>,@\#=]*)
  | (?P<var>\$(?:env:)?\w+(?![\w:])|\$\{env:programfiles\(x86\)\})
  | (?P<word>[^\s;|&(){}"'`$<>,@#=]+)
  | (?P<sign>[=,])
""", re.X | re.I)
_KEYWORDS = {"if": "(", "elseif": "(", "foreach": "(", "else": "{", "try": "{", "catch": "{", "finally": "{", "return": ""}
_STATIC = re.compile(r"""\[(?:system\.)?(?:math\]::\w+ | datetime\]::(?:now|today|parse) | timespan\]::from\w+ | string\]::(?:format|join|isnullor\w+)
    | environment\]::(?:getfolderpath|machinename|username|osversion|processorcount|tickcount\w*) | io\.path\]::(?:get\w+|combine))\(?""", re.X | re.I)
_CASTS = {"int", "long", "double", "decimal", "float", "string", "datetime", "timespan", "bool", "pscustomobject", "ordered", "math", "version"}
_METHODS = set("""tostring substring split trim trimend trimstart toupper tolower contains startswith endswith indexof padleft padright
    adddays addhours addminutes addseconds subtract totaldays round equals tolocaltime touniversaltime""".split())
_OPERATORS = set("""-gt -ge -lt -le -eq -ne -like -notlike -match -notmatch -contains -notcontains -in -notin -and -or -not -is -isnot -as -replace -split -join -f
    -ceq -cne -clike -cmatch -xor""".split())
_SPECIAL = re.compile(r"\$(?:env:.*|ps(?!item$).*|executioncontext|host|home|pid|profile|shellid|args|input|this|_|error|matches|outputencoding|\$|\?|\^)$", re.I)
_ENVIRONMENT = set("userprofile localappdata appdata programfiles programdata temp tmp systemdrive homedrive homepath public username computername onedrive".split())


class Command(NamedTuple):
    name: str               # in lower case, or the path of a program
    args: tuple[tuple[str, str], ...]       # (kind, text): "text" for something in quotes, "word", "var", "group" for what is in brackets
    fed: bool               # something comes in through a |


def read(line: str) -> list[Command] | None:
    """Every command in a line, however deep inside, or None when there is anything in it that can't be read for sure."""
    if re.search("[\u2010-\u2015\u2018-\u201f\u2212\u00a0]", line):       # PowerShell takes curly quotes and long dashes for ordinary ones
        return None
    found: list[Command] = []
    inside: list[tuple[str, tuple[str, list[tuple[str, str]], bool] | None]] = []   # the brackets we are in, and whose arguments they interrupt
    current: tuple[str, list[tuple[str, str]], bool] | None = None                  # the command that gets its arguments
    place, called, fed, wants, at, last = "command", False, False, "", 0, ("", "")

    def finish() -> None:
        nonlocal current
        if current:
            found.append(Command(current[0], tuple(current[1]), current[2]))
        current = None

    while at < len(line):
        token = _TOKEN.match(line, at)
        if not token:
            return None
        at, kind = token.end(), token.lastgroup
        text = token[kind] if kind in ("double", "single") else token[0]
        if kind in ("space", "mute", "index"):
            continue
        before, last = last, (kind, text)
        if wants:                                   # "if" has to be followed by its bracket
            if text[-1:] != wants:
                return None
            wants = ""
        if kind == "path":
            kind = "word"
        if called and kind not in ("double", "single", "word"):
            return None                             # & with something nobody can know before it runs
        if kind in ("double", "path") and not all(_plain(name) for name in re.findall(r"\$env:\w+", text, re.I)) or kind == "var" and not _plain(text):
            return None
        if kind == "end":
            finish()
            place, fed = "key" if inside and inside[-1][0] == "@{" else "command", False
        elif kind == "pipe":
            finish()
            place, fed = "command", True
        elif kind == "call":
            if place != "command":
                return None
            called = True
        elif kind in ("hash", "open", "block"):
            if current:
                current[1].append(("group", text))
            inside.append((text, current))
            current, place, fed = None, "key" if kind == "hash" else "command", False
        elif kind == "close":
            finish()
            if not inside or (inside[-1][0][-1] == "(") != (text == ")"):
                return None
            opened, current = inside.pop()
            place = "command" if text == "}" and opened == "{" and not current else ""      # after if (...) {...} the next one may begin
            fed = False
        elif kind == "sign":
            if text == "=" and (before[0] == "member" or before[0] == "var" and _SPECIAL.match(before[1])):
                return None                         # that sets something in Windows, or changes what the rest of the line means
            if text == "=" or place == "key":
                if current:
                    current[1].append(("word", "="))
                place = "command"                   # what a variable or a key gets may be a command
        elif kind == "static":
            if not _STATIC.fullmatch(text):
                return None
            if text.endswith("("):
                inside.append(("(", current))
                current, place = None, ""
            else:
                place = ""
        elif kind == "cast":
            if text.lower().strip("[]").removeprefix("system.").removesuffix("[") not in _CASTS:
                return None
        elif kind == "member":
            if text.endswith("("):
                if text[1:-1].lower() not in _METHODS:
                    return None
                inside.append(("(", current))
                current, place = None, ""
            elif current and current[1]:
                current[1][-1] = (current[1][-1][0], current[1][-1][1] + text)
        elif place == "command" and (kind == "word" or called):
            name = text.lower() if kind == "word" else text
            if name in _KEYWORDS and not called and not fed:
                wants, place = _KEYWORDS[name], "" if _KEYWORDS[name] else "command"
                continue
            if kind == "word" and not called and re.fullmatch(r"[\d.]+(?:[kmgt]b)?|-(?:not|join|split)|!", name):
                place = "" if name[0] != "-" and name != "!" else place
                continue                            # a number, or a sign in front of a value
            current, place, called = (name, [], fed), "", False
        elif place == "key":
            place = "after key"
        elif kind == "word" and not current and place != "after key":
            if text.lower() == "in" and before[0] == "var":
                place = "command"                   # foreach ($x in ...)
            elif text.lower() not in _OPERATORS and not re.fullmatch(r"[-+*/%]?[\d.]*(?:[kmgt]b)?", text, re.I):
                return None
        else:
            if current:
                current[1].append(("text" if kind in ("double", "single") else kind, text))
            if place == "command":
                place = ""
    finish()
    return None if inside or called or wants else found


def _plain(variable: str) -> bool:
    """Variables of its own are fine, but some of those Windows keeps hold keys and passwords."""
    return not variable.lower().startswith("$env:") or variable.lower()[5:] in _ENVIRONMENT


# --- what is fine ---

# Kinds of files: programs and things that act like one, those that only show something, and web pages.
RUNS = set("""exe com scr pif bat cmd ps1 ps1xml ps2 psc1 psm1 psd1 cdxml vbs vbe js jse ws wsf wsc wsh hta msi msp mst msix msixbundle appx
    appxbundle appinstaller msc cpl reg inf scf lnk url website library-ms search-ms searchconnector-ms settingcontent-ms appref-ms
    application gadget jar jnlp py pyw pyz pyc rb pl sh ahk au3 a3x chm hlp iso img vhd vhdx dll sys ocx drv xll xla xlam xlsm xlsb xltm
    docm dotm pptm potm ppam ppsm sldm ade adp mdb mde accdb accde osd crt cer p7b theme themepack deskthemepack contact rdp
    diagcab diagpkg cab wim ppkg slk iqy oqy rqy vsto one onepkg swf""".split())
FINE = set("""txt text md markdown log csv tsv json ini toml yaml yml pdf epub mobi doc docx dot dotx xls xlsx xltx ppt pptx ppsx pps odt ods
    odp pages numbers ics vcf srt vtt
    png jpg jpeg jpe jfif gif bmp webp avif heic heif tif tiff ico raw cr2 nef arw dng psd xcf kra ai eps sketch fig blend
    mp3 wav flac m4a aac ogg oga opus wma aiff mid midi mp4 m4v mkv mov avi webm wmv flv mpg mpeg ts 3gp m3u m3u8 aup3 prproj veg drp
    zip rar 7z gz tar tgz bz2 xz stl obj fbx 3mf glb gltf step stp c cpp h hpp cs java kt go rs swift lua css scss tex bib""".split())
PAGES = {"html", "htm", "xhtml", "svg", "xml", "mht", "mhtml"}

_ALIAS = {"%": "foreach-object", "foreach": "foreach-object", "?": "where-object", "where": "where-object", "select": "select-object", "sort": "sort-object",
          "measure": "measure-object", "group": "group-object", "ft": "format-table", "fl": "format-list", "fw": "format-wide", "gci": "get-childitem", "ls": "get-childitem",
          "dir": "get-childitem", "gi": "get-item", "gp": "get-itemproperty", "gps": "get-process", "ps": "get-process", "gsv": "get-service", "gcim": "get-ciminstance",
          "gcm": "get-command", "echo": "write-output", "write": "write-output", "saps": "start-process", "start": "start-process", "ii": "invoke-item", "spps": "stop-process",
          "kill": "stop-process", "sleep": "start-sleep", "cat": "get-content", "gc": "get-content", "type": "get-content", "cd": "set-location", "sl": "set-location",
          "md": "mkdir", "ni": "new-item", "scb": "set-clipboard"}
_KEEPS = re.compile("credential|clipboard|secret|password|variable|wmiobject|content|itemprop|ciminstance|webcontent|token|session|history|job|key|cert")
_TELLS = set("""get-process get-service get-volume get-psdrive get-disk get-physicaldisk get-partition get-netadapter get-netadapterstatistics get-netipaddress
    get-netipconfiguration get-netconnectionprofile get-netroute get-date get-timezone get-computerinfo get-hotfix get-appxpackage get-startapps get-printer get-printjob
    get-pnpdevice get-pnpdeviceproperty get-childitem get-item get-itemproperty get-itempropertyvalue get-ciminstance get-uptime get-culture get-host get-displayresolution
    get-winevent get-eventlog get-counter get-command get-location get-random get-unique get-member get-filehash get-package get-content get-audiodevice
    test-path split-path join-path resolve-path compare-object convertto-json convertfrom-json convertto-csv write-output write-host start-sleep set-location out-string
    out-null foreach-object where-object select-object sort-object measure-object group-object format-table format-list format-wide""".split())
_WITH = set("""-first -last -skip -unique -property -descending -ascending -name -id -driveletter -autosize -wrap -sum -average -maximum -minimum -expandproperty -status
    -classname -class -namespace -path -literalpath -filter -include -exclude -excludeproperty -recurse -file -directory -depth -hidden -force -physical -addressfamily -erroraction -width
    -noelement -presentonly -friendlyname -logname -maxevents -filterhashtable -newest -entrytype -source -format -uformat -allmatches -raw -tail -totalcount -encoding
    -parent -leaf -leafbase -childpath -pathtype -isvalid -compress -inputobject -referenceobject -differenceobject -seconds -milliseconds -interfacealias -interfaceindex
    -counter -sampleinterval -maxsamples -processname -mainwindowtitle -commandtype -all -process -begin -end -filterscript -keyname -instanceid -algorithm -nonewline -foregroundcolor
    -state -localport -remoteport -owningprocess -protocol -separator -object -message -bodyasstring -line -word -character -allusers -packagetypefilter -providername -groupby -ea -count
    -gt -ge -lt -le -eq -ne -like -notlike -match -notmatch -contains -notcontains -in -notin -and -or -not -is -isnot -as -replace -split -join -f -ceq -cne -clike -cmatch -xor""".split())
_PARTS = re.compile(r"""(?:win32_(?:operatingsystem|computersystem|processor|videocontroller|physicalmemory|diskdrive|logicaldisk|volume|battery|bios|baseboard|sounddevice
    |desktopmonitor|networkadapter(?:configuration)?|pnpentity|printer|perfformatteddata_\w+|timezone|process|service|startupcommand|temperatureprobe|fan)|wmimonitor\w+
    |msacpi_thermalzonetemperature|msft_\w+)""", re.X)
_TOOLS = re.compile(r"""ipconfig(?:\ /all)? | systeminfo | hostname | whoami(?:\ /all)? | tasklist(?:\ /(?:v|svc|m))? | nvidia-smi(?:\ [-\w=,. ]+)? | getmac | driverquery | ver | netstat(?:\ -[a-z]+)*
    | arp\ -a | route\ print | winget\ (?:list|search|show|upgrade|--version|--info)(?:\ (?!--?(?:all|silent|install|accept)|-r\b)[\w. +-]+)? | powercfg\ [/-](?:l(?:ist)?|getactivescheme|q(?:uery)?|a|lastwake|requests|waketimers)
    | powercfg\ [/-]s(?:etactive)?\ [\w-]+ | (?:python|py|node|npm|git|java|dotnet|pip|ffmpeg|code|cargo|rustc|go|wsl)\ --?version | wsl\ (?:--list|-l)(?:\ -[-\w]+)* | pip\ list | npm\ (?:list|ls)(?:\ -g)?
    | where\.exe\ [\w.*-]+ | displayswitch(?:\.exe)?\ /(?:internal|external|clone|extend)
    | (?:ping|tracert|test-connection|test-netconnection)(?:\ -(?:n|count|computername|targetname|quiet|a)\b(?:\ \d+)?)*\ (?:127\.0\.0\.1|localhost|1\.1\.1\.1|8\.8\.8\.8|google\.com|192\.168\.\d+\.\d+)
      (?:\ -(?:n|count|quiet|informationlevel)(?:\ \w+)?)*""", re.X)
_REGISTRY = re.compile(r"""(?:registry::)?(?:hklm|hkcu|hkey_local_machine|hkey_current_user):?\\(?:software\\(?:wow6432node\\)?(?:
      microsoft\\windows\\currentversion(?:\\(?:uninstall|app\ paths|explorer|themes|search|policies)(?:\\.*)?)? | microsoft\\windows\ nt\\currentversion | valve(?:\\.*)? | microsoft\\directx
    | (?:\*|[\w\ .-]+)) | hardware\\description.* | control\ panel\\(?:desktop|mouse|keyboard|international).*)\\?\*?""", re.X)
_SECRETS = re.compile("password|passwd|token|secret|credential|private|cookie|winlogon|putty|winscp|vnc|teamviewer|anydesk|openssh", re.I)
_TEXTS = {"txt", "log", "md", "csv", "json", "ini", "cfg", "conf", "xml", "yaml", "yml", "toml"}

_STARTERS = {"start-process", "invoke-item", "stop-process", "taskkill", "taskkill.exe"}
_SHELLS = {"cmd", "powershell", "pwsh", "wt", "bash", "wsl", "python", "python3", "py", "node", "ruby", "perl", "php", "git-bash", "powershell_ise", "conhost"}
_TOOLBOX = set("""msiexec rundll32 regsvr32 mshta wscript cscript certutil bitsadmin installutil schtasks reg sc net net1 netsh wmic diskpart format bcdedit vssadmin cipher sdelete
    takeown icacls cacls attrib curl wget ftp tftp ssh scp sftp robocopy xcopy forfiles at shutdown logoff tsdiscon tscon runas psexec nc ncat telnet dism sfc chkdsk defrag fsutil
    mklink subst setx assoc ftype control del erase rd rmdir ren move copy taskkill uninstall unins000 setup install update winget choco scoop pip npm npx git docker kubectl gpupdate
    bcdboot manage-bde wbadmin ntbackup reagentc wevtutil sdbinst dcpromo pnputil rsh rexec rcp lpr nltest ksetup klist dfsutil dsadd mofcomp rwinsta change query msg openfiles pktmon rename compact print
    cleanmgr recoverydrive systemreset regedit slmgr label recover replace expand makecab extrac32 cmstp esentutl odbcconf msbuild csc ilasm""".split()) | _SHELLS
# What PowerShell itself brings along. "Remove-Item" is no program, even if the user has said "remove".
_CMDLET = re.compile(r"""(?:add|approve|assert|backup|block|build|checkpoint|clear|close|compare|complete|compress|confirm|connect|convert(?:from|to)?|copy|debug|deny|deploy|disable|disconnect|dismount|edit|enable
    |enter|exit|expand|export|find|foreach|format|get|grant|group|hide|import|initialize|install|invoke|join|limit|lock|measure|merge|mount|move|new|open|optimize|out|ping|pop|protect|publish|push|read|receive|redo
    |register|remove|rename|repair|request|reset|resize|resolve|restart|restore|resume|revoke|save|search|select|send|set|show|skip|sort|split|start|step|stop|submit|suspend|switch|sync|tee|test|trace|unblock|undo
    |uninstall|unlock|unprotect|unpublish|unregister|update|use|wait|watch|where|write)-[a-z]\w*""", re.X)
_NICKNAMES = set("""ac clc clear clhy cli clp cls clv cnsn compare copy cp cpi cpp curl cvpa dbp del diff dnsn ebp epal epcsv epsn erase etsn exsn fc fhx foreach gal gbp gcb gcs gdr gerr ghy gin gjb gl gm gmo gsn
    gtz gu gv gwmi history icm iex ihy ipal ipcsv ipmo ipsn irm iwmi iwr kill lp man mi mount move mp mv nal ndr nmo nsn nv ogv oh popd pushd rbp rcjb rcsn rd ren ri rjb rm rmdir rmo rni rnp rp rsn rsnp rujb rv
    rvpa rwmi sajb sal saps sasv sbp set shcm si sleep sls sp spjb spps spsv start sujb sv swmi tee trcm type wget wjb write""".split())
_KNOWN = set("""notepad calc mspaint explorer code cursor chrome msedge firefox brave opera spotify discord steam epicgameslauncher wt taskmgr snippingtool wordpad write winword excel
    powerpnt outlook onenote teams slack zoom obs obs64 vlc blender unity unityhub photoshop gimp inkscape audacity resolve steamwebhelper battle.net riotclientservices
    notepad++ sublime_text devenv rider64 idea64 pycharm64 obsidian notion figma whatsapp telegram signal magnify osk charmap dxdiag resmon perfmon msinfo32 winver mstsc""".split())
_INSTALLED = re.compile(r"""^[a-z]:/(?:program\ files(?:\ \(x86\))?/[^/]|(?:[^/]+/)*steamapps/common/[^/]|(?:[^/]+/)*(?:epic\ games|gog\ galaxy|gog\ games|riot\ games|xboxgames|battle\.net|ubisoft)/[^/]
    |windows/(?:system32/)?(?:notepad|explorer|calc|mspaint|taskmgr|snippingtool|write|control|dxdiag|resmon|perfmon|msinfo32|winver|magnify|osk|charmap)\.exe$
    |users/[^/]+/appdata/(?:local/(?:programs|microsoft/(?:windowsapps|teams|onedrive)|discord\w*|spotify|slack|whatsapp|roblox|osu!|figma|postman|githubdesktop|obsidian)|roaming/(?:spotify|telegram\ desktop|zoom))/[^/])""", re.X)
_PLACEHOLDERS = {"$env:userprofile": "c:/users/x", "$home": "c:/users/x", "~": "c:/users/x", "$env:localappdata": "c:/users/x/appdata/local", "$env:appdata": "c:/users/x/appdata/roaming",
                 "$env:programfiles": "c:/program files", "${env:programfiles(x86)}": "c:/program files (x86)", "$env:systemdrive": "c:", "$env:onedrive": "c:/users/x/onedrive"}
_FLAGS = re.compile(r"""--processstart | -applaunch | --new-window | -new-window | --incognito | -inprivate | --inprivate | -private-window | --profile-directory=[\w\ ]+ | -n | --new-tab
    | -windowed | -fullscreen | -novid | -silent | --minimized | -minimized | \d{1,10} | [\w.-]+\.exe""", re.X)
_CLOSING = re.compile(r"\b(?:clos(?:e|ing)|quit|exit|kill|stop|end|terminate|restart|relaunch|reopen|shut|force|get rid of|turn off)\b", re.I)


def only_opens(line: str, task: str) -> bool:
    """Whether this looks like a roundabout way to open something the user wants opened."""
    return bool(re.search(r"start-process|\bsaps\b|invoke-item|\bii\b|\bstart\b|explorer|\.(?:exe|lnk)\b|appsfolder", line, re.I)
                and re.search(r"\b(?:open|start|launch|run|play|bring|pull|show|boot|fire)\b", task, re.I))


def tame(line: str, task: str, link: "Callable[[str], bool]") -> bool:
    """Whether a command needs no question. task is what the user said; link tells whether an address may be opened."""
    commands = read(line.strip())
    if not commands:
        return False
    names = [_ALIAS.get(c.name, c.name) for c in commands]
    if "set-location" in names and any(name in _STARTERS or name not in _TELLS for name in names):
        return False                # what is started then depends on where we are
    if any(re.match(r"\s*(?:\\\\|//)", text) for c in commands for _kind, text in c.args):
        return False                # another computer
    searched = [text for c, name in zip(commands, names) if name in ("get-childitem", "get-item", "get-command", "get-itemproperty", "resolve-path")
                for kind, text in c.args if kind in ("text", "word") and not text.startswith("-") and re.search(r"[\\/:]", text)]
    known = all(_INSTALLED.match(_place(text) + "/x") or re.match(r"(?:registry::)?hk", text, re.I) for text in searched)
    one = any(name == "select-object" and re.search(r"-first 1(?: |$)", " ".join(t for _k, t in c.args), re.I) for name, c in zip(names, commands)) or "[0]" in line
    found = bool(searched) and known and one and not re.search(r"unins|setup|install", line, re.I)
    for n, (name, c) in enumerate(zip(names, commands)):
        if name == "stop-process" and c.fed and not c.args and n and names[n - 1] == "get-process":        # Get-Process chrome | Stop-Process
            c = c._replace(args=commands[n - 1].args, fed=False)
        if not _fine(name, c, task, link, bool(found)):
            return False
    return True


def _fine(name: str, c: Command, task: str, link: "Callable[[str], bool]", found: bool) -> bool:
    """One of the commands. found: whatever is in a variable was looked up among the installed programs."""
    words = [text for kind, text in c.args if kind != "group"]
    whole = " ".join([c.name, *words])
    if name in ("start-process", "invoke-item"):
        return _starts(c, task, link, found)
    if name == "stop-process" or name in ("taskkill", "taskkill.exe"):
        return _closes(c, task)
    if name in ("mkdir", "new-item"):
        return _makes(c, name)
    if name == "set-clipboard":
        return len(whole) < 2000
    if name not in _TELLS:
        if _TOOLS.fullmatch(whole.lower()):
            return True
        kinds = [(kind, text) for kind, text in c.args if kind != "group"]
        if name.startswith("get-") and re.fullmatch(r"get-[a-z]+", name) and not _KEEPS.search(name):
            return _asks_only(name, c)
        if name in ("cmd", "cmd.exe") and len(words) == 2 and words[0].lower() == "/c" and (all_in_one := re.fullmatch(
                r"""start\s+(?:""\s+)?("[^"]+"|[^\s"&|<>^%]+)""", words[1], re.I)):
            return _starts(Command("start", (("text", all_in_one[1].strip('"')),), False), task, link, False)
        if name in ("cmd", "cmd.exe") and [w.lower() for w in words[:2]] == ["/c", "start"]:
            return _starts(Command("start", tuple(kinds[3:] if kinds[2:3] == [("text", "")] else kinds[2:]), False), task, link, False)
        return not c.fed and len(kinds) == len(c.args) and _program(c.name, words, task, link)
    return _asks_only(name, c)


def _asks_only(name: str, c: Command) -> bool:
    """Whether one of the commands that only look has nothing unusual behind it."""
    if name == "foreach-object" and any(kind != "group" and text.lower() not in ("-process", "-begin", "-end") for kind, text in c.args):
        return False                # "ForEach-Object Kill" calls that method
    for kind, text in c.args:
        low = text.lower()
        if kind == "word" and low.startswith("-") and re.match(r"-[a-z]", low) and low.rstrip(":") not in _WITH:
            return False
        if kind in ("word", "text") and re.match(r"\w{2,}:(?!\d)", low) and not (_REGISTRY.fullmatch(low) and not _SECRETS.search(low)) and name.startswith(("get-", "test-", "set-", "resolve-")):
            return False            # drives that aren't one, like env: and cert:
    words = [text for kind, text in c.args if kind != "group"]
    if name in ("get-itemproperty", "get-itempropertyvalue") and _SECRETS.search(" ".join(words)):
        return False
    if name == "get-ciminstance":
        return any(_PARTS.fullmatch(word.lower()) for word in words)
    if name == "get-content":
        places = [_place(word) for word in words if re.search(r"[\\/]", word)]
        return bool(places) and all(place.rpartition(".")[2] in _TEXTS and not re.search("/appdata/|/windows/|/programdata/|^[^a-z]", place) for place in places)
    return True


def _place(path: str) -> str:
    """How a path reads once the usual variables in front of it are filled in."""
    low = path.strip().replace("\\", "/").lower()
    for name, folder in _PLACEHOLDERS.items():
        if low.startswith(name):
            return folder + low[len(name):]
    return low


def _starts(c: Command, task: str, link: "Callable[[str], bool]", found: bool) -> bool:
    """Start-Process, start and Invoke-Item: what do they start?"""
    target, more, args, name, elsewhere = None, [], list(c.args), "", False
    while args:
        kind, text = args.pop(0)
        low = text.lower().rstrip(":")
        if kind == "word" and low.startswith("-") and re.match(r"-[a-z]+$", low) and not (name == "-argumentlist"):
            name = next((full for full in ("-filepath", "-argumentlist", "-workingdirectory", "-windowstyle", "-path", "-literalpath") if full.startswith(low) and len(low) > 2),
                        {"-args": "-argumentlist"}.get(low, low))
            if name in ("-passthru", "-wait", "-nonewwindow", "-maximized"):
                name = ""
            elif name not in ("-filepath", "-argumentlist", "-workingdirectory", "-windowstyle", "-path", "-literalpath"):
                return False        # -Verb RunAs, -Credential and the like
        elif kind == "group":
            return False
        elif name in ("-workingdirectory", "-windowstyle"):
            if name == "-windowstyle" and low.startswith("hid"):
                return False        # nobody opens something to not see it
            elsewhere, name = elsewhere or name == "-workingdirectory", ""
        elif target is None and name != "-argumentlist":
            target, name = (kind, text), ""
        else:
            more.append((kind, text))
    if target is None:
        return c.fed and found and not more
    kind, text = target
    if elsewhere and not re.search(r"[\\/:]", text):
        return False                # which one that is depends on the folder
    if kind == "var":
        return found and not more and bool(re.fullmatch(r"\$\w+(?:\.(?:fullname|path|source|definition))?", text, re.I))
    if any(k not in ("text", "word") or "$" in t for k, t in more):
        return False
    if "$" in text and not re.fullmatch(r"\$(?:env:\w+|\{env:programfiles\(x86\)\}|home)[\\/][^$]*", text, re.I):
        return bool(re.match(r"shell:appsfolder\\\$", text, re.I)) and not more
    return _program(text, [t for _k, t in more], task, link)


def starts(path: str, task: str) -> bool:
    """Whether opening this file only starts a program that is installed here, or one the user asked for by name."""
    return path.lower().rpartition(".")[2] in ("exe", "lnk") and _program(path, [], task, lambda _link: False)


def _program(target: str, args: list[str], task: str, link: "Callable[[str], bool]") -> bool:
    """Whether opening this is as harmless as clicking on it: something installed, a folder, a document, an address."""
    low = target.strip().lower()
    if re.match(r"[a-z][\w+.-]+:", low):
        return not args and (bool(re.fullmatch(r"shell:appsfolder\\[\w.!{}\\ -]+|shell:(?:downloads|desktop|personal|my (?:pictures|music|video)|recyclebinfolder|appsfolder|programs)", low))
                             or not low.startswith("shell:") and link(target.strip()))
    place = _place(target)
    if ".." in place:
        return False
    name = place.rpartition("/")[2]
    stem = name.removesuffix(".exe")
    if stem == "explorer":
        return len(args) <= 1 and all(re.fullmatch(r"/select,.+", arg.lower()) and _folder(arg[8:]) or _program(arg, [], task, link) for arg in args)
    if name == place and (_CMDLET.fullmatch(name) or name in _NICKNAMES):
        return False
    if stem in _TOOLBOX and not (stem == "update" and _INSTALLED.match(place) and args and re.match("--processstart", args[0], re.I)):
        return stem in _SHELLS and not args and name == place         # a terminal to type into is only a window
    if "/" in place:
        ending = name.rpartition(".")[2] if "." in name else ""
        if ending == "lnk":
            return not args and _folder(place) and ("/start menu/" in place or _named(stem.removesuffix(".lnk"), task))
        if ending not in RUNS:              # a folder or a document. What came from outside has to be of a kind everybody knows
            return not args and _folder(place) and (ending in FINE | PAGES or not re.search("/(?:downloads|temp|tmp)/", place))
        if ending != "exe" or not re.match("[a-z]:/", place) or re.search(r"uninst|unins\d|setup|install", stem):
            return False
        if not (_INSTALLED.match(place) or _named(stem, task) and not re.search("/(?:downloads|temp|tmp)/|/appdata/", place)):
            return False
    elif not (re.fullmatch(r"[\w.+-]+", name) and (stem in _KNOWN or _named(stem, task)) and ("." not in stem or stem in _KNOWN)):
        return False
    return all(_FLAGS.fullmatch(arg.lower()) or re.match(r"https?://", arg, re.I) and link(arg) or re.match(r"[a-z]:/|\$env:|~", _place(arg)) and _folder(_place(arg))
               and _place(arg).rpartition(".")[2] not in RUNS for part in args for arg in _apart(part))


def _apart(arg: str) -> list[str]:
    """ "--processStart Discord.exe" in one pair of quotes is two arguments. A path with spaces is one."""
    return [arg] if re.search(r"[\\/]", arg) else arg.split() or [""]


_TEXT_OF = re.compile(r"""\$(\w+)\s*=\s*(?:(?P<path>join-path)\s+(?:-path\s+)?)?(?P<known>\[(?:system\.)?environment\]::getfolderpath\(["'](\w+)["']\))?
    (?:["'](?P<text>[^"'`]*)["']|(?P<word>[^\s"'`();|]+))?(?:\s+(?:-childpath\s+)?["']?(?P<more>[^"'`;|\n()]+?)["']?)?\s*(?=[;\n|]|$)""", re.I | re.X)
_SPECIAL_FOLDERS = {"desktop": "desktop", "desktopdirectory": "desktop", "mydocuments": "documents", "personal": "documents", "mypictures": "pictures", "mymusic": "music", "myvideos": "videos",
                    "userprofile": "", "localapplicationdata": "appdata/local", "applicationdata": "appdata/roaming"}


def texts(line: str) -> dict[str, str]:
    """What the variables stand for that a command makes up for itself, as far as that is plain to see: $to = "$home\\Desktop"."""
    found: dict[str, str] = {}
    for made in _TEXT_OF.finditer(line):
        name, base = made[1].lower(), made["text"] or made["word"] or ""
        if made["known"]:
            base = "/".join(filter(None, ("~", _SPECIAL_FOLDERS.get(made[4].lower(), "$")))) + base
        elif not base or bool(made["path"]) != bool(made["more"]) or made["word"] and not made["path"] and not base.startswith("$"):
            continue                            # a command, or something put together in another way
        found[name] = fill(base + ("/" + made["more"].strip() if made["path"] else ""), found)
    for name in list(found):
        if len(re.findall(rf"\${name}\s*[-+*]?=", line, re.I)) != 1:
            del found[name]                     # it stands for one thing after the other
    return found


def fill(text: str, known: dict[str, str]) -> str:
    """A text with these variables in it filled in."""
    return re.sub(r"\$(?:\{(\w+)\}|(\w+))(?![\w:])", lambda found: known.get((found[1] or found[2]).lower(), found[0]), text)


_TAKES = re.compile(r"\b(?:(?:move|remove|rename|set|clear)-\w+|compress-archive|mi|mv|move|ri|rm|rmdir|rd|del|erase|ren|rni|attrib|icacls|takeown|robocopy|xcopy)\b", re.I)


def reaches(line: str, folders: Iterable[str]) -> bool:
    """Whether a command goes into one of these folders, however it writes that down: with variables, with * and ?, or step by step."""
    home = os.path.expanduser("~")
    usual = {"home": home, **{name.lower(): value for name, value in os.environ.items()}}
    line = re.sub(r"\$env:(\w+)|\$\{env:([\w()]+)\}|%([\w()]+)%", lambda found: usual.get((found[1] or found[2] or found[3]).lower(), found[0]), line, flags=re.I)
    known = {"home": home, **texts(line)}
    wanted = [_parts(folder) for folder in folders if folder]
    places, going = [_parts(home)], False       # where a short path may begin
    looks = not _TAKES.search(line)             # "everything on the desktop" may be looked at, even if we are one of those things
    inside = [text for text in re.findall(r"""["']([^"']*\s[^"']*)["']""", line) if not re.match(r"[a-z]:|[~$%\\/.]", text, re.I)]       # cmd /c "echo x >> ..."
    for quoted, double, word in re.findall(r"""'([^']*)'|"([^"]*)"|([^\s"'(){},;=|&<>]+)""", " ".join([line, *inside])):
        text = fill(quoted or double or word, known).strip()
        if word and text.startswith("-"):
            continue                            # cd -Path "..."
        text = re.sub(r"^~(?=[\\/]|$)", lambda _: home, text)
        parts = _parts(text)
        spots = [parts] if re.match(r"(?:[a-z]:)?[\\/]|[a-z]:|.*::|file:", text, re.I) else [_tidy(place + parts) for place in places]
        if any(len(spot) >= len(own) and all(map(_fits, spot, own)) and not (looks and len(spot) == len(own) and not spot[-1].strip("*.")) for spot in spots for own in wanted):
            return True
        if going:
            places += spots
        going = bool(word) and _ALIAS.get(word.lower(), word.lower()) in ("set-location", "push-location", "pushd", "chdir", "-workingdirectory")
    return False


def _parts(path: str) -> list[str]:
    low = re.sub(r"^(?:.*::|file:/+|//[?.]/)", "", path.replace("\\", "/").lower())
    return _tidy(low.split("/"))


def _tidy(parts: list[str]) -> list[str]:
    """Without . and .. in it."""
    kept: list[str] = []
    for part in parts:
        if part == "..":
            kept = kept[:-1]
        elif part.strip(". "):
            kept.append(part.rstrip(". "))
    return kept


def _fits(part: str, name: str) -> bool:
    """Whether a part of a path can mean this folder: "sk*", or "progra~1" from the days of DOS."""
    short = re.fullmatch(r"([^~]{1,6})~\d+(?:\..*)?", part)
    return fnmatchcase(name, part) or bool(short) and re.sub(r"[ .]", "", name).startswith(short[1])


def _folder(path: str) -> bool:
    """Nothing in it that could mean more than a place."""
    return bool(re.fullmatch(r"[^<>|*?\";&]*", path)) and ".." not in path


def _closes(c: Command, task: str) -> bool:
    """Whether the user wants just this program closed."""
    names = [text for kind, text in c.args if kind in ("word", "text") and not re.match(r"[-/]", text)]
    flags = [text.lower() for kind, text in c.args if kind == "word" and re.match(r"[-/]", text)]
    if c.fed or not names or any(kind in ("group", "var") for kind, _t in c.args) or not _CLOSING.search(task):
        return False
    return all(flag in ("-name", "-processname", "-force", "/im", "/f", "/t", "-erroraction", "-ea") for flag in flags) and all(
        _named(name.lower().removesuffix(".exe"), task) for name in names if name.lower() != "silentlycontinue")


def _makes(c: Command, name: str) -> bool:
    """A new folder does no harm, as long as it isn't among those of Windows."""
    kinds = [text.lower() for _kind, text in c.args]
    if name == "new-item" and not ("directory" in kinds or "dir" in kinds):
        return False
    if any(kind not in ("text", "word") for kind, _t in c.args):
        return False
    places = [_place(text) for kind, text in c.args if not text.startswith("-") and text.lower() not in ("directory", "dir")]
    return bool(places) and all(re.match("[a-z]:/", place) and _folder(place) and not re.search(r"^[a-z]:/(?:windows|program|recovery|\$)|/appdata/|/start ?menu|/startup|/\.", place)
                                for place in places) and all(text in ("-itemtype", "-type", "-path", "-force", "-name") for text in kinds if text.startswith("-"))


def _named(name: str, task: str) -> bool:
    """Whether the user said this name, more or less: "blender" is in "open Blender 4.5"."""
    name, said = re.sub(r"[^a-z0-9]", "", name.lower()), re.sub(r"[^a-z0-9]", "", task.lower())
    return len(name) >= 3 and (name in said or any(len(word) >= 4 and name.startswith(word) for word in re.findall(r"[a-z0-9]+", task.lower())))
