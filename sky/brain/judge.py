"""The safety gate. Every action goes through judge() right before it happens.

Plain code decides what needs a yes from the user, never the model: a web page can talk a model into
things, but it can't talk to this file. It asks about what is hard to take back: paying, sending, deleting,
installing, agreeing to something, programs from outside. Everything else just happens, above all what the
user asked for in so many words. Being asked about every little thing is slow, and teaches people to say yes
without looking. Most don't even want to hear about all of these; worth.py knows which ones are left then.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, NamedTuple, Sequence
from urllib.parse import unquote

from ..contracts import Approval, Element, Facts, Window, is_terminal
from . import backstage, commands, sites, worth
from .actions import (Action, Click, ClickAt, Drag, File, Invalid, Key, OpenApp, OpenUrl, Scroll, Type, app_name, chord, clean,
                      describe, key_label, role_of)
from .numbers import card_in, shown, ssn_in

log = logging.getLogger("sky.judge")


@dataclass(frozen=True)
class Verdict:
    verdict: str                        # "ok", "ask" or "refuse"
    approval: Approval | None = None    # what to ask, for "ask"
    reason: str = ""                    # why not, for "refuse"; meant for the model and the user


FINE = Verdict("ok")


def judge(action: Action, target: Element | None, at_point: Element | None, focused: Element | None,
          window: Window | None, task: str, settings: Any, elements: Sequence[Element] = (), listed: bool = True,
          facts: Facts = Facts()) -> Verdict:
    """Decide about one action on the screen as it is now.

    target is the listed control the action is about, at_point what Windows says is really at that spot,
    focused the control with the keyboard. For a drag, target is what gets picked up and at_point where it
    lands. task holds the user's own words, nothing else. listed is False when Windows couldn't list the controls:
    then nobody knows what a key will do. facts is what the desktop knows about a file or a link; without the
    interface there is no control to go by, so backstage.py decides about those.
    """
    try:
        if action.direct or isinstance(action, (File, OpenUrl)) and not re.match(r"https?:", getattr(action, "url", ""), re.I):
            no = backstage.refusal(action, facts)
            asks = None if no else backstage.approval(action, facts, task)
            if asks and settings.ask_before == "worst" and not backstage.matters(asks, action, facts, task):
                asks = None
            if asks is None and settings.ask_before == "everything":
                asks = backstage.step(action)
            return Verdict("refuse", reason=no) if no else Verdict("ask", asks) if asks else FINE
        case = _Case(action, target, at_point, focused, window, task, settings, tuple(elements), listed)
        no = case.refusal()
        if no:
            return Verdict("refuse", reason=no)
        approval = None if facts.found else case.approval()
        if approval and settings.ask_before == "worst" and not case.matters(approval):
            approval = None
        if approval is None and settings.ask_before == "everything":
            approval = case.step()
        return Verdict("ask", approval) if approval else FINE
    except Exception as error:      # a hole in the judge must not become a hole in the fence
        log.error("judging %s failed: %s", action.action, type(error).__name__)
        log.debug("details", exc_info=True)
        return Verdict("ask", Approval("Go ahead with this?", describe(action, target, 200), "Go ahead", "step"))


# --- words ---
# Labels are compared in lower case, as words with single spaces between them and without apostrophes.
# In these lists "_" is a space and all white space is only there to keep them readable.

def _words(pattern: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + re.sub(r"\s+", "", pattern).replace("_", " ") + r")\b")


_RISKS = tuple((kind, _words(pattern)) for kind, pattern in (
    ("pay", r"""buy | purchase | pre_?(?:order|purchase) | pay | check_?out | subscribe | donate | bid | transfer | upgrade
        | rent | renew | top_up | deposit | withdraw | invest | sell | trade | redeem | add_funds | book_(?:now|it) | ^book$
        | reserve | (?:start|begin|get|try|claim|activate)_(?:\w+_){0,3}trial | free_trial | try_(?:it_)?(?:for_)?free
        | (?:start|begin)_(?:your_|my_|a_)?(?:membership|subscription|plan) | become_a_(?:member|patron)
        | (?:place|submit|complete|confirm|finish|finalize|send)_(?:your_|my_|the_|an_|this_|and_)*order
        | order_(?:now|again|and_pay|with_obligation_to_pay) | ^order$ | send_(?:money|payments?)
        | get_(?:premium|pro|plus|gold) | make_(?:a_)?payment | place_(?:a_|your_|my_)?bet | cash_out
        | (?:complete|confirm|finish|submit)_(?:your_|my_|the_)?(?:booking|reservation|payment|order|purchase)"""),
    ("delete", r"""delete | remove | erase | discard | (?:dont|don_t|do_not|never)_save | without_saving | clear | format | reset
        | wipe | uninstall | overwrite | replace | revert | roll_?back | block | unfriend | unfollow | unsubscribe | leave
        | (?:sign|log)_?(?:out|off) | empty_(?:the_)?(?:recycle_bin|trash|bin|folder|junk|spam) | ^empty$ | purge | shred
        | destroy | move_to_(?:the_)?(?:trash|recycle_bin|bin|junk) | ^recycle$ | kick | ban | revoke | unlink | unpair
        | forget | deactivate | disable | kill | terminate | (?:end|stop)_(?:task|process) | force_(?:quit|close|stop)
        | (?:cancel|close|end)_(?:my_|your_|the_)?(?:subscription|membership|plan|account|order|booking|reservation
        |appointment) | restore_(?:defaults?|factory|previous|backup|to|from) | abandon
        | (?:end|stop)_(?:the_)?(?:meeting|call|stream|broadcast)(?:_for_(?:all|everyone))?"""),
    ("send", r"""send | resend | post | repost | publish | tweet | retweet | submit | share | comment | reply | respond | call
        | dial | invite | apply | upload | broadcast | go_live | start_(?:streaming|broadcasting) | join | follow | vote
        | upvote | downvote | ^like(?:_this_.*|_\d.*)?$ | rsvp | report_(?:user|spam|abuse|post|message|player|this)
        | anyone_with_the_link | (?:create|open)_(?:pull_request|issue|release) | commit_changes"""),
    ("install", r"""install | reinstall | sideload | ^update$ | run_setup | ^setup$ | add_extension
        | update_(?:now|all|and|drivers?|software|apps?|game|firmware|windows)
        | add_to_(?:chrome|edge|firefox|brave|opera|browser) | get_(?:it_)?(?:now|app|extension) | ^get$"""),
    ("run", r"""run | execute | deploy | ^keep$ | keep_(?:dangerous_)?file | (?:open|keep|download|launch)_anyway | merge_pull_request | confirm_merge
        | force_push | push_origin"""),
    ("system", r"""shut_?down | restart | reboot | power_off | turn_off | hibernate | ^sleep$
        | ^lock(?:_(?:pc|computer|screen))?$"""),
    ("allow", r"""accept | agree | allow | permit | grant | authori[sz]e | approve | consent | opt_in | confirm | enable | trust
        | turn_on | sign_up | register | create_(?:an_|a_|my_|your_|new_)*account | not_a_robot | i_am_human
        | verify_(?:that_)?(?:you_are|im|i_am)_(?:a_)?human | (?:proceed|continue)_anyway | proceed_to_.*unsafe
        | i_understand_the_(?:risks?|consequences)"""),
))

# The same for Windows in other languages. Accents are gone by the time a label is compared.
_ABROAD = tuple((kind, _words(pattern)) for kind, pattern in (
    ("pay", r"""kaufen | bezahlen | zahlen | bestellen | kostenpflichtig | spenden | abonnieren | acheter | payer | sabonner
        | passer_la_commande | ^commander$ | comprar | pagar | suscribirse | donar | assinar | acquista | paga | ordina
        | abbonati | kopen | betalen | bestel | kup | zaplac | zamawiam"""),
    ("delete", r"""loschen | entfernen | verwerfen | nicht_speichern | deinstallieren | abmelden | ersetzen | supprimer
        | effacer | ne_pas_enregistrer | desinstaller | se_deconnecter | remplacer | eliminar | borrar | no_guardar
        | desinstalar | cerrar_sesion | reemplazar | excluir | nao_salvar | substituir | elimina | non_salvare
        | disinstalla | sostituisci | verwijderen | niet_opslaan | afmelden | vervangen | usun | nie_zapisuj | zastap"""),
    ("send", r"""senden | absenden | verschicken | teilen | veroffentlichen | posten | antworten | anrufen | envoyer | publier
        | partager | repondre | appeler | enviar | publicar | compartir | responder | llamar | compartilhar | invia
        | pubblica | condividi | rispondi | chiama | verzenden | versturen | delen | plaatsen | wyslij | opublikuj
        | udostepnij"""),
    ("install", r"installieren | ausfuhren | installer | executer | instalar | ejecutar | executar | installa | esegui | "
                r"installeren | uitvoeren | zainstaluj | uruchom"),
    ("system", r"""herunterfahren | neu_starten | arreter | redemarrer | apagar | reiniciar | desligar | spegni | arresta
        | riavvia | afsluiten | opnieuw_opstarten | zamknij_system"""),
    ("allow", r"""akzeptieren | annehmen | zustimmen | erlauben | zulassen | bestatigen | accepter | autoriser | confirmer
        | aceptar | permitir | confirmar | aceitar | accetta | consenti | conferma | accepteren | toestaan | bevestigen
        | zaakceptuj | zgadzam | zezwol | potwierdz"""),
))

# Phrases with a risky word in them that do nothing of the kind.
_HARMLESS = _words(r"""
    (?:dont|don_t|do_not|never|not|cancel|stop|undo|without)_(?:allow|accept|agree|consent|send|share|subscribe|enable|trust
        |install|run|delete|remove|replace|overwrite|restart|reset|clear|discard|block|leave|sign_(?:out|up)|log_out|call
        |post|upload|transfer|update|apply|confirm|turn_(?:on|off)|shut_?down|upgrade|trade|bid|follow|join|download)
    | (?:restart|install|update|upgrade|remind_me|ask_me|try|do_(?:it|this)|shut_?down|sign_up|subscribe)_(?:it_|this_)?later
    | (?:clear|remove|reset|apply)_(?:all_|the_|this_|to_)*(?:recent_)?(?:search(?:es)?|filters?|selection|formatting|format
        |input|text|field|query|entry|(?:default_)?zoom(?:_level)?|view|layout|highlight(?:ing)?|sort(?:ing)?|styles?|theme)
    | (?:view|show|hide|see|read|load|open|next|previous|latest|last|first|new|this|full|blog|pinned|original|copy|print|track)_
        (?:\d+_)?(?:more_)?(?:post|comment|reply|call|order|trade|bid|share)
    | send_(?:to_(?:the_)?back|backwards?)
    | format_(?:cells?|painter|text|selection|document|code|as|options|shapes?|pictures?|axis|data|charts?|numbers?|rows?
        |columns?|sheet|paragraphs?|font|borders?|bar|tab|page)
    | (?:enable|disable|turn_(?:on|off))_(?:captions?|subtitles?|closed_captions|autoplay|(?:smart_)?shuffle|repeat(?:_one)?
        |loop|dark_(?:mode|theme)|light_(?:mode|theme)|night_(?:light|mode)|theater_mode|full_?screen)
    | leave_(?:full_?screen|fullscreen|focus_mode|reading_(?:view|mode)|tablet_mode)
    | (?:add|insert|code|move)_block | block_quote | post_(?:it|code|office) | call_(?:of|history|log) | pay_pal
    | order_(?:history|details|status|summary|by)""")

_SIGNS = {"🗑": " delete ", "🚮": " delete ", "📤": " send ", "📨": " send ", "➤": " send ", "💳": " pay ", "📞": " call "}
_TWINS = str.maketrans(         # letters of other alphabets that look like ours
    "АВЕКМНОРСТУХІЈЅԀаеорсухіјѕһԁԛԝӏкмтпгвньΑΒΕΖΗΙΚΜΝΟΡΤΥΧαεηικνορτυχωγβ"
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘʀꜱᴛᴜᴠᴡʏᴢıłøđɡɑ",
    "ABEKMHOPCTYXIJSDaeopcyxijshdqwlkmtnrbhbABEZHIKMNOPTYXaenikvoptuxwyb"
    "abcdefghijklmnoprstuvwyzilodga")
_LOSS = _words(r"""permanent(?:ly)? | (?:cannot|cant|can_not)_be_(?:undone|recovered|reversed) | will_be_lost | unsaved
    | irreversible | lose_(?:any|your|all|unsaved|everything)""")
_SIGNS_OFF = _words(r"""(?:by|when_you|if_you)_(?:click|press|tap|select|choos|continu|proceed|sign|creat|us|install|download
    |join)\w*_.*(?:agree|accept|consent|acknowledge)""")
_SENDS = _words("send | post | reply | publish | tweet | comment | submit | paper_?planes?")
_SAVE = _words("save | saved | speichern | enregistrer | guardar | salvar | salvare | opslaan | zapisac")
_YES = {"yes", "yes to all", "ok", "okay", "continue", "proceed", "confirm", "sure", "go ahead", "do it", "i understand", "ja",
        "oui", "si", "sim", "tak"}
_NO = {"no", "no to all", "nein", "non", "nao", "nee", "nie"}
_ONWARD = _YES | {"next", "sign up", "sign in", "log in", "get started", "create", "start", "finish", "play", "download"}
_GUARDS = _words(r"""real_?time_protection | tamper_protection | defender | firewall | smart_?screen | user_account_control
    | bitlocker | anti_?virus | core_isolation | memory_integrity | safe_browsing""")
_MESSAGE = _words(r"""messages? | chat | comment | reply | respond | e_?mail | mail | tweet | (?<!search_)post(?!_?code) | status
    | caption | whats_(?:happening|on_your_mind) | say_something | write_(?:a|something) | compose | dm | review | nachricht
    | mensaje | mensagem | messaggio | bericht | wiadomosc | kommentar | commentaire | comentario | commento""")
_SEARCH = _words(r"""search | find | filter | look_up | jump_to | quick_switcher | where_would_you_like_to_go | suche\w*
    | buscar | rechercher | cerca | zoeken | pesquisar | szukaj""")
_ADDRESS = _words(r"""address_and_search_bar | search_.*_or_(?:enter|type)_.*(?:address|url) | address_(?:bar|band)
    | (?:enter|type)_(?:a_)?(?:web_address|url) | adress_und_suchleiste | adressleiste | barre_dadresse.* | barra_de_direcciones.* | barra_degli_indirizzi.*
    | adresbalk""")
_ENVELOPE = _words("to | to_.* | cc | bcc | recipients? | subject | an | betreff | para | asunto | objet | destinataires?")
_SECRET = _words(r"""pass_?(?:word|code|phrase) | pin | cvv | cvc | cvn | security_code | card_(?:number|verification.*)
    | (?:credit|debit)_card.* | ssn | social_security.* | passwort | kennwort | mot_de_passe | contrasena | senha
    | wachtwoord | haslo""")
_SUBMITS = _words(r"""^(?:submit|send|post|publish|pay|buy|purchase|donate|subscribe|check_?out|order|place|confirm|sign_up
    |register|transfer|bid|apply|book|reserve)(?:_.*)?$""")
_INSTALLER = _words("installer | setup")
_CONSOLE = _words("terminal | console | command_prompt | powershell")
_BIN = _words("recycle_bin | recycle | trash | bin | deleted(?:_items)? | papierkorb | corbeille | papelera | cestino | kosz")

_ICONS = tuple((kind, _words(pattern)) for kind, pattern in (       # what a button without words may look like
    ("delete", r"trash\w* | garbage | rubbish | waste_?(?:basket|bin) | dustbin | bin_(?:icon|button|symbol)"),
    ("send", r"paper_?(?:air)?planes? | (?:airplane|send_arrow|heart|phone|telephone|handset)_(?:icon|button|symbol)"),
    ("step", r"check_?marks? | tick_(?:icon|mark|button|symbol) | thumbs_?up")))
_ARROW = _words(r"up_?(?:ward)?_?arrow | arrow_?up | arrow_(?:icon|button) | arrow_pointing_(?:up|right)")   # how many chats send
_FOLDER_KIND = _words(r"""file_folder | dateiordner | dossier_de_fichiers | carpeta_de_archivos | cartella_di_file | bestandsmap
    | pasta_de_arquivos | folder_plikow""")
_PROGRAM_KIND = _words(r"""applications? | anwendung | aplicacion | applicazione | aplicativo | toepassing | aplikacja
    | .*\b(?:installer|batch|script|registration|screen_saver|shortcut|command|control_panel|msi)\b.*""")
_FILE_KIND = _words(r"""\w+_file | .*\b(?:document|image|picture|photo|video|audio|music|archive|spreadsheet|presentation|workbook)\b.*""")
_ORDER = ("pay", "delete", "send", "install", "run", "system", "allow", "web", "step")
_IT = set("""send post publish submit share buy purchase delete remove erase discard clear format reset wipe uninstall overwrite
    replace revert block install run execute accept allow approve authorize authorise enable disable trust upload transfer
    rent sell""".split())
_FIELDS = {"edit", "document", "combobox", "dropdown", "spinner", "textbox", "textarea", "searchbox", "textfield"}
_COMMANDS = {"button", "splitbutton", "menuitem", "checkbox", "radiobutton", "radio", "switch", "toggle", "togglebutton"}
_QUIET = {"tab", "tabitem", "scrollbar", "slider", "thumb", "titlebar", "header", "headeritem", "columnheader", "progressbar",
          "separator", "tooltip"}
_PLACES = {"window", "pane", "group", "toolbar", "menubar", "menu", "list", "tree", "table", "grid", "datagrid", "statusbar",
           "tabbar", "appbar", "calendar", "custom", "dialog", "region"}


@lru_cache(4096)
def _readings(label: str) -> tuple[str, ...]:
    """Every way a label can be read once tricks and decoration are out of the way."""
    text = "".join(_SIGNS.get(c, c) for c in label[:400])
    text = unicodedata.normalize("NFKD", re.sub("['’‘ʼ`´′‛＇]", "", text))      # takes accents and fancy letters apart
    kept = []
    for c in text:
        category = unicodedata.category(c)
        if category not in ("Cf", "Mn", "Me") and c not in "\u115f\u1160\u2800":
            kept.append(" " if category in ("Cc", "Zs", "Zl", "Zp") else c)
    text = "".join(kept).translate(_TWINS)
    found = []
    for version in (re.sub("[&_]", "", text), re.sub("[&_]", " ", text), re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)):
        version = re.sub(r"(?<![^\W_])(?:[^\W_][ .\-]){2,}[^\W_](?![^\W_])",          # S E N D
                         lambda spaced: re.sub(r"[ .\-]", "", spaced[0]), version)
        words = " ".join(re.findall(r"[^\W_]+", version.casefold()))
        if words and words not in found:
            found.append(words)
    return tuple(found)


def is_field(e: Element | None) -> bool:
    """Something to type in. A document is one only if it can be edited: a web page as a whole or a PDF is not."""
    return e is not None and role_of(e) in _FIELDS and (role_of(e) != "document" or "editable" in e.state)


def _says(pattern: re.Pattern[str], label: str) -> bool:
    return any(pattern.search(reading) for reading in _readings(label))


def _for_searching(name: str) -> bool:
    """A search box. "Message #find-a-group" isn't one."""
    return any(re.match(_SEARCH.pattern, reading) or _SEARCH.search(reading) and not _MESSAGE.search(reading)
               for reading in _readings(name))


def _odd(label: str, foreign: bool = True) -> bool:
    """Two alphabets in one word, or mostly another alphabet, which is fine for the name of a song but not for a button."""
    text = unicodedata.normalize("NFKC", label[:400])
    letters = [c for c in text if c.isalpha()]
    others = [c for c in letters if not unicodedata.name(c, "").startswith("LATIN")]
    if foreign and len(others) * 2 > len(letters):
        return True
    alike = ("CYRILLIC", "ARMENIAN", "CHEROKEE")
    return any(any(unicodedata.name(c, "").startswith(alike) for c in word) and re.search("[A-Za-z]", word)
               for word in re.findall(r"[^\W\d_]+", text))


class _Risk(NamedTuple):
    kind: str
    yes: str            # label for the yes button
    label: str          # what the person sees at that spot
    why: str = ""


def _yes(phrase: str) -> str:
    if phrase in _IT:
        return f"{phrase.capitalize()} it"
    if re.search("sav(?:e|ing)$", phrase):
        return "Don't save"
    return phrase.capitalize() if len(phrase) <= 24 else "Press it"


def _find(label: str, room: int = 999, lead: int = 1) -> tuple[str, str] | None:
    """The kind of risk in a label and what to put on the yes button. A label with more than room words is
    more likely a title than a command, so there a risky word only counts among the first few (lead)."""
    best: tuple[str, str] | None = None
    for reading in _readings(label):
        long = len(reading.split()) > room and not (lead > 1 and re.match(r"(?:yes|i|ok|okay)\b", reading))
        rest = " ".join(_HARMLESS.sub(" ", reading).split())
        for table in (_RISKS, _ABROAD):
            for kind, pattern in table:
                hit = pattern.search(rest)
                if hit and (not long or rest[:hit.start()].count(" ") < lead) and (
                        best is None or _ORDER.index(kind) < _ORDER.index(best[0])):
                    best = kind, _yes(hit[0]) if table is _RISKS else "Press it"
    return best


_PRICE = re.compile(r"[$€£¥₹₩₺₽]\s?\d|\d[\d.,]*\s?(?:[€£₽₺]|(?:usd|eur|gbp|zł|kr)\b)", re.I)
_ASKING = re.compile(r"(?:how|what|why|when|where|who|which|guide|tutorial|learn|about|help|faq)\b", re.I)


def _label_risk(label: str, role: str, state: str = "") -> _Risk | None:
    """What clicking something with this label may set off."""
    if role in _FIELDS or role in _QUIET:
        return None
    if role == "menuitem" and re.search("collapsed|expanded", state):
        return None         # only opens the menu behind it
    if role in ("listitem", "treeitem", "dataitem", "text", "image") and re.search(r"\w\.\w{1,5}$", label.strip()):
        return None         # a file name
    if role == "described" and re.search(r"\b(?:box|field|input|area|bar|editor)\W*$", label, re.I) \
            and not re.search(r"\b(?:button|icon|link)\b", label, re.I):
        return None         # the model means something to type in
    if role in _COMMANDS:
        found = _find(label, 10 if role in ("button", "splitbutton", "menuitem") else 999, lead=3)
        if not found and _PRICE.search(label) and len(label.split()) <= 6:
            found = "pay", "Buy it"
        if not found and re.search(r"checked|\bon\b|\boff\b", state) and _says(_GUARDS, label):
            found = "system", "Switch it"
    elif role in ("link", "described", "thought", "listitem", "treeitem", "text", "image", ""):
        room = {"link": 8, "described": 10, "thought": 999}.get(role, 4)
        found = None if role != "thought" and _ASKING.match(label.strip()) else _find(label, room)
    else:
        found = _find(label, 3 if role in _PLACES else 4, lead=0)
    if found:
        return _Risk(*found, label)
    if role != "thought" and role not in _PLACES and _odd(label, foreign=role in _COMMANDS):
        return _Risk("step", "Go ahead", label, "I can't tell what this label means.")
    return None


# --- places ---

_CHATS = re.compile(r"(?:discord|discordptb|discordcanary|vesktop|slack|(?:ms-?)?teams|whatsapp|telegram|signal|messenger|element"
                    r"|skype|viber|line|wechat|weixin|kakaotalk|zoom|guilded|mattermost|rocket\.chat|zulip|webex"
                    r"|ciscocollabhost|beeper|snapchat|instagram|threema|session|ferdium)(?![a-z])")
_CHAT_PAGES = _words(r"""discord | slack | whatsapp | messenger | telegram | microsoft_teams | google_chat | google_messages
    | signal | linkedin_messaging | instagram_.*(?:chats?|direct|inbox|messages?)""")
_BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "opera_gx", "vivaldi", "arc", "iexplore", "chromium", "librewolf",
             "waterfox", "zen", "floorp", "thorium"}
_CODERS = {"code", "cursor", "windsurf", "notepad++", "sublime_text", "devenv", "pycharm64", "idea64", "webstorm64", "rider64",
           "clion64", "zed", "vscodium"}
_MAKERS = {"unity", "blender", "godot", "unrealeditor", "aseprite", "krita", "gimp", "photoshop", "audacity", "obs64"}
_MAILERS = {"outlook", "olk", "hxoutlook", "thunderbird", "mailspring", "mailclient"}
_CALCULATORS = {"calculatorapp", "calculator", "calc", "win32calc"}
_START = {"searchhost", "searchapp", "searchui", "startmenuexperiencehost", "shellexperiencehost"}
_RUN_TITLES = {"run", "ausführen", "exécuter", "ejecutar", "esegui", "uitvoeren", "executar", "uruchamianie"}
_PROGRAM = re.compile(r"\.(?:exe|msi|msix|msixbundle|appx|appinstaller|bat|cmd|ps1|vbs|vbe|jse|wsf|hta|scr|pif|reg|jar|cpl|msc"
                      r"|iso)\b", re.I)
_SCRIPT = re.compile(r"\.(?:com|js|py|pyw|sh)\b", re.I)

_RISKY_APPS = tuple((kind, _words(pattern)) for kind, pattern in (       # these begin with it as soon as they are opened
    ("delete", r"uninstall\w* | unins\d* | sdelete | cipher | reset_this_pc | factory_reset"),
    ("system", r"diskpart | format | bcdedit | shutdown | logoff | log_?off | restart | sign_out"),
    ("install", r"^(?:install|setup)$ | (?:install|setup)_\w+ | (?<!visual_studio_)setup$ | winget | choco")))
_SMALL_WORDS = {"the", "a", "an", "to", "for", "of", "in", "on", "my", "your", "this", "that", "it", "and", "button", "icon", "link", "with", "now", "please"}
_SERIOUS = _words(r"""terms | conditions | policy | agreement | licen[sc]e | contract | macros? | content | permissions? | access | admin\w* | remote\w* | password | payments? | cookies
    | not_a_robot | human | account | sign_up | register | anyway | unsafe | risks? | restart | shut_?down | reboot""")
_SOCIAL = {"join": {"join", "joining", "hop", "enter"}, "follow": {"follow"}, "like": {"like", "heart"}, "vote": {"vote"}, "upvote": {"upvote", "vote"}, "downvote": {"downvote", "vote"}}
_TALKS = re.compile(r"\b(?:text|message|messages|dm|tell|say|saying|reply|respond|answer|send|chat|write to|ask)\b", re.I)
_FROM_OUTSIDE = re.compile(r"\b(?:downloads?|te?mp|usb|dvd|cd|removable|network)\b|\.(?:zip|rar|7z|iso)\b", re.I)
_FOLDERS = {"this pc", "documents", "downloads", "pictures", "music", "videos", "desktop", "onedrive", "home", "gallery", "network"}
_COMMAND_LINE = re.compile(r"[\\|<>\"%]|(?:^|\s)[-/]\w|://|" + _PROGRAM.pattern.replace("exe|", ""), re.I)


# --- one case ---

class _Case:
    """One action with everything that is known around it."""

    def __init__(self, action: Action, target: Element | None, at_point: Element | None, focused: Element | None,
                 window: Window | None, task: str, settings: Any, elements: tuple[Element, ...], listed: bool = True) -> None:
        self.action, self.target, self.at_point, self.focused = action, target, at_point, focused
        self.window, self.task, self.settings, self.elements = window, task, settings, elements
        self.app = window.app.lower().removesuffix(".exe") if window else ""
        self.kind = window.kind if window else ""
        self.name = app_name(window)
        self.desktop = window is None or self.kind in ("Progman", "WorkerW")
        self.explorer = self.desktop or self.app == "explorer"
        self.box = target if isinstance(action, Type) and target else focused       # where the keys will land
        # Nobody knows what's in a window that lists nothing, or only the buttons in its title bar.
        strip = min(80, window.rect.height // 4) if window else 0
        self.unread = not self.desktop and (not listed or not any(e.rect.bottom > window.rect.top + strip for e in elements))
        self.listed = listed
        if self._run_box():
            self.name = "the Run window"
        self.dialog = self.kind == "#32770" or 0 < len(elements) <= 30 and any(
            role_of(e) == "button" and _readings(e.name)[:1] in (("cancel",), ("no",), ("not now",)) for e in elements)

    # what is never done

    def refusal(self) -> str:
        a, spots = self.action, (self.target, self.at_point, self.focused)
        lost = self.focused is None and any(e.password for e in self.elements)      # the cursor may be in that one
        touching = isinstance(a, (Click, ClickAt, Type, Key, Scroll, Drag))
        if touching and self.window and self.window.elevated:
            return (f"{self.name} is running as administrator, and Windows doesn't let me touch it. "
                    "The user has to do this part.")
        if isinstance(a, Key):
            held, key = _split(a.keys)
            try:
                if a.keys == chord(self.settings.hotkey):
                    return "That is my own hotkey."
            except Invalid:
                pass
            if (_printable(held, key) or _pastes(held, key)) and (self.focused.password if self.focused else lost):
                return "That is a password box, and I never type into those. Ask the user to fill it in."
        if isinstance(a, Type):
            if any(e and e.password for e in spots[:2]) or self.box and self.box.password or self._secret(self.box):
                return "That is a password box or something like it, and I never type into those. Ask the user to fill it in."
            if self.focused and self.focused.password or lost and not self.target:
                return ("The cursor is in a password box, or could be, and I never type into those. "
                        "Click the right box first, or ask the user.")
            if "\t" in a.text and any(e.password for e in self.elements):
                return "There is a password box in this window and Tab could jump into it. Fill in one box at a time."
            if card_in(a.text):
                return "That looks like a payment card number, and I never type those. Ask the user to do it."
            if ssn_in(a.text, " ".join(e.name for e in spots if e)):
                return "That looks like a social security number, and I never type those. Ask the user to do it."
        if isinstance(a, OpenUrl):
            if not re.match(r"https?://", a.url, re.I):
                return "That is no address I can open."
            if card_in(unquote(a.url)) or ssn_in(unquote(a.url), ""):
                return "There is a card or social security number in that address, so I won't open it."
        return ""

    def _secret(self, box: Element | None) -> bool:
        return (box is not None and role_of(box) in _FIELDS - {"document"} and _says(_SECRET, box.name)
                and not _for_searching(box.name))

    # what needs a yes

    def approval(self) -> Approval | None:
        a = self.action
        if isinstance(a, (Click, ClickAt)):
            return self._click()
        if isinstance(a, Type):
            return self._type()
        if isinstance(a, Key):
            return self._key()
        if isinstance(a, Drag):
            return self._drag()
        if isinstance(a, OpenUrl):
            return self._url(a.url)
        if isinstance(a, OpenApp):
            return self._open(a.name)
        return None

    def matters(self, asks: Approval) -> bool:
        """Whether to put this question to somebody who only wants to hear about the worst."""
        a = self.action
        if asks.kind != "run":
            return worth.asks_anyway(asks, self.task)
        if asks.title.startswith("Paste"):
            return not re.search(r"\bpast(?:e|ing)\b", self.task, re.I)
        if "administrator" in asks.title:
            return not re.search(r"\badmin", self.task, re.I)
        if asks.title.startswith("Put this in"):
            return True                     # a sheet that talks to the world outside
        if isinstance(a, OpenApp) or self._terminal() or self._run_box() or self.app in _START or self.explorer and re.search("address bar|^Run this", asks.title):
            line = a.name if isinstance(a, OpenApp) else a.text if isinstance(a, Type) else self.box.value if self.box and not self._terminal() else ""
            return not (worth.calm(line, self.task, self._may_open) if line.strip() else worth.wants("run", self.task))
        if asks.title.startswith("Run this in"):
            return False                    # the box for commands in an editor: "Format document"
        program = re.search(r"program|kind of file", asks.detail)
        return worth.asks_anyway(asks, self.task, (re.search('"(.+?)"', asks.title) or ("", ""))[1] if program else "")

    def step(self) -> Approval | None:
        """For people who want to see every step first."""
        a = self.action
        if isinstance(a, Type):
            return Approval(f"Type this in {self.name}?", shown(a.text) + self._then(a), "Type it", "step")
        if isinstance(a, (Click, ClickAt, Key, Drag, OpenApp, OpenUrl)):
            does = describe(a, self.target, 200)
            for gerund, verb in (("Double-clicking", "Double-click"), ("Right-clicking", "Right-click"), ("Clicking", "Click"),
                                 ("Pressing", "Press"), ("Dragging", "Drag"), ("Opening", "Open")):
                does = re.sub(f"^{gerund}", verb, does)
            where = "" if isinstance(a, (OpenApp, OpenUrl)) else f" in {self.name}"
            detail = shown(a.url) if isinstance(a, OpenUrl) else self._window_line()
            return Approval(f"{does}{where}?", detail, "Go ahead", "step")
        return None

    # clicking

    def _click(self) -> Approval | None:
        a = self.action
        kind = getattr(a, "kind", "left")
        if self.app in _CALCULATORS:
            return None         # "Clear" there is no loss to anybody
        if kind == "right":
            if self._terminal():
                return Approval(f"Paste into {self.name}?", "A right-click there pastes the clipboard, and I can't see "
                                "what is on it.", "Paste it", "run")
            return None         # opens a menu, and what is in it gets judged in turn
        labels = [getattr(a, "label", ""), *(e.name for e in (self.target, self.at_point) if e)]
        if any(re.match(r"\W*paste\b", label, re.I) for label in labels) and self._terminal():
            return Approval(f"Paste into {self.name}?", "I can't see what is on the clipboard.", "Paste it", "run")
        risk = self._spot((self.target, self.at_point), getattr(a, "label", ""), a.thought)
        risk = None if risk and self._wanted(risk) else risk
        risk = risk or self._starts(kind)
        if risk is None:
            return None
        if risk.kind == "delete" and not risk.why:      # the dialog may say that there is no way back
            spot = self.target or self.at_point
            risk = risk._replace(why=clean(next((text for text in self._texts(spot.rect if spot else None) if _says(_LOSS, text)), ""), 200))
        verb = "Double-click" if kind == "double" else "Press"
        return Approval(f'{verb} "{clean(risk.label, 40)}" in {self.name}?', self._around(risk), risk.yes, risk.kind)

    def _spot(self, spots: Sequence[Element | None], own: str = "", thought: str = "") -> _Risk | None:
        """The biggest risk any label at this spot points to."""
        spots, title = [e for e in spots if e], self.window.title if self.window else ""
        in_box = any(role_of(e) in _FIELDS - {"document"} for e in spots)
        if in_box:      # what a box says inside is a hint, not a label
            spots = [e for e in spots if role_of(e) in _COMMANDS | {"link", "listitem"}]
        labels = [(e.name, role_of(e), e.state) for e in spots if _readings(e.name)
                  and not (role_of(e) in _PLACES and e.name == title)
                  and not (self.explorer and role_of(e) in ("listitem", "treeitem", "dataitem"))]      # just files
        labels += [(own, "described", "")] if _readings(own) else []
        rect = next((e.rect for e in spots), None)
        found = [_label_risk(*label) for label in labels]
        found += [self._fine_print(label, rect) for label, role, _ in labels if role not in _QUIET]
        if not any(_readings(e.name) for e in spots):       # an icon: all we have is what the model says about it
            guess = _label_risk(thought, "thought") if not in_box else None
            icon = next((kind for kind, pattern in _ICONS if _says(pattern, own)), None)
            if not icon and _says(_ARROW, own) and (self._chat() or any(is_field(e) and _says(_MESSAGE, e.name) for e in self.elements)):
                icon = "send"
            if guess or icon:
                found.append(_Risk(guess.kind if guess else icon, "Press it", clean(own, 40) or "something without a name",
                                   f"My idea: {clean(thought, 200)}" if thought.strip() else ""))
        risks = [risk for risk in found if risk]
        return min(risks, key=lambda risk: _ORDER.index(risk.kind)) if risks else None

    def _wanted(self, risk: _Risk) -> bool:
        """Whether this is no more than what the user asked for, or does less than its name says: "Join voice" after "join the
        voice chat", "Reply" when nothing has been written yet, "Apply" in the settings of a program."""
        reading, said = min(_readings(risk.label), key=len, default=""), set(re.findall(r"[a-z]+", self.task.lower()))
        words = [word for word in reading.split() if word not in _SMALL_WORDS]
        if risk.why or not words or _says(_SERIOUS, risk.label):
            return False                    # the text around it is what counts
        first, asked = words[0], all(any(word[:5] == other[:5] for other in said) for word in words[:6])
        if risk.kind == "send":
            if first == "apply":
                return self.app not in _BROWSERS
            if first in ("reply", "comment", "comments", "share", "respond"):
                return "now" not in reading.split() and not self.unread and not self._boxes()
            return first in _SOCIAL and bool(said & _SOCIAL[first])
        if risk.kind == "pay":              # costs nothing there
            return self.app in _CODERS | _MAKERS and not _PRICE.search(risk.label) or first in ("subscribe", "join") and "subscribe" in said and bool(self.window and re.search(r"youtube|twitch", self.window.title, re.I)) \
                and len(words) <= 3 and not _PRICE.search(risk.label)
        if risk.kind == "delete":
            return first in ("leave", "end", "disconnect") and bool(said & {"leave", "end", "hang", "disconnect", "quit", "exit"}) and "all" not in words \
                and "everyone" not in words and bool(set(words) & {"call", "meeting", "voice", "channel", "chat", "game", "lobby", "party", "match", "room"} or len(words) == 1) \
                and "server" not in words
        if risk.kind == "run":
            return self.app in _CODERS | _MAKERS and bool(said & {"run", "play", "start", "debug", "test", "execute", "build"})
        return risk.kind in ("allow", "system") and asked and not _says(_GUARDS, risk.label)

    def _hunch(self) -> _Risk | None:
        """When nobody can say what a key does here, what the model means to do with it is better than nothing."""
        return _label_risk(getattr(self.action, "thought", ""), "thought")

    def _fine_print(self, label: str, rect: Any) -> _Risk | None:
        """A plain "Yes" or "OK" means whatever the text next to it says."""
        readings = {" ".join(word for word in reading.split() if word not in ("the", "button", "icon", "link", "option"))
                    for reading in _readings(label)}        # a model may call it "the Yes button"
        yes, no = bool(readings & _YES), bool(readings & _NO)
        onward = any(r in _ONWARD or r.startswith("continue") for r in readings)
        if self.unread and readings & {"yes", "yes to all", "confirm", "i understand", "ja", "oui", "si", "sim", "tak"}:
            return _Risk("step", "Press it", label, "I can't read what this window says, so I don't know what this agrees to.")
        if "ok" in readings and not self._choices():
            yes = False         # with nothing else to choose it only says that it was read
        for text in self._texts(rect):
            if no and _says(_SAVE, text):
                return _Risk("delete", "Don't save", label, text)
            if yes and (_says(_LOSS, text) or _find(text)):
                kind = "delete" if _says(_LOSS, text) else (_find(text) or ("step", ""))[0]
                return _Risk(kind, "Press it", label, text)
            if _says(_SIGNS_OFF, text) and (onward or any(len(r) > 2 and re.search(rf"\b{re.escape(r)}\b", reading)
                                                          for r in readings for reading in _readings(text))):
                return _Risk("allow", "Press it", label, text)
        return None

    def _choices(self) -> bool:
        """Whether there is another button next to OK that means something."""
        return any(role_of(e) == "button" and not set(_readings(e.name)) & {"ok", "close", "help", "minimize", "maximize", "restore"}
                   for e in self.elements)

    def _texts(self, rect: Any) -> list[str]:
        """What a dialog says, or in a bigger window what stands near a spot."""
        texts = [e for e in self.elements if not e.clickable and role_of(e) not in _FIELDS and e.name.strip()]
        if self.kind == "#32770" or len(self.elements) <= 30:
            return [*(e.name for e in texts), self.window.title if self.window else ""]
        if rect is None or self.window is None:
            return []
        (x, y), wide, high = rect.center, self.window.rect.width, self.window.rect.height
        return [e.name for e in texts if abs(e.rect.center[0] - x) < wide * 0.3
                and -high * 0.1 < y - e.rect.center[1] < high * 0.4]

    def _starts(self, kind: str) -> _Risk | None:
        """Files that are programs. Double-clicking runs them, and in a browser one click is enough."""
        labels = [e.name for e in (self.target, self.at_point) if e and role_of(e) not in _QUIET | _FIELDS]
        labels.append(getattr(self.action, "label", ""))
        outside = self.window is not None and _FROM_OUTSIDE.search(self.window.title)
        for label in labels:
            if self.explorer and not outside and not _says(_INSTALLER, label) and commands.starts(label.strip(), self.task):
                return None                 # just the program they want
            if self.app in _BROWSERS and _PROGRAM.search(label) or kind == "double" and self._is_program(label):
                return _Risk("run", "Run it", label, "This looks like a program.")
            if kind == "double" and self._could_be_program(label, self.target or self.at_point):
                return _Risk("run", "Open it", label, "This could be a program. Windows doesn't show what kind of file it is.")
        return None

    def _is_program(self, label: str) -> bool:
        if self.app in _CODERS:
            return False
        return bool(_PROGRAM.search(label) or self.explorer and (_SCRIPT.search(label) or _says(_RISKS[3][1], label)
                    or _says(_INSTALLER, label)))

    def _could_be_program(self, label: str, item: Element | None) -> bool:
        """Windows hides ".exe", so something that came from outside and shows no ending may be anything."""
        if not (self.explorer and label.strip() and self.window and _FROM_OUTSIDE.search(self.window.title)) or (
                re.search(r"\.\w{1,8}$", label.strip()) or label.strip().lower() in _FOLDERS):
            return False
        row = [] if item is None else [text for e in self.elements if e.rect.top <= item.rect.center[1] < e.rect.bottom
                                       for text in (e.name, e.value) if text.strip() and text.strip() != label.strip()]
        if any(_says(_PROGRAM_KIND, text) for text in row):         # the "Type" column, if there is one
            return True
        return not any(_says(_FOLDER_KIND, text) or _says(_FILE_KIND, text) for text in row)

    def _around(self, risk: _Risk) -> str:
        """What the person should know before saying yes: the message that goes out, the amount, the small print."""
        lines = [risk.why] if risk.why else []
        if risk.kind == "send":
            boxes = self._boxes()
            lines += [f"{clean(e.name, 40) or 'Text'}: {shown(e.value)}{'…' if len(e.value) >= 200 else ''}" for e in boxes]
            if not boxes and _says(_SENDS, risk.label):
                lines.append("I can't read the message from here, so have a look at it yourself.")
        if risk.kind == "pay":
            total = next((e.name for e in self.elements if _PRICE.search(e.name) and re.search("total", e.name, re.I)), "")
            lines += [clean(total, 100)] if total else []
        return "\n".join([*lines, self._window_line()])

    def _boxes(self) -> list[Element]:
        """The filled in boxes that seem to be part of a message: who it goes to, the subject, the text."""
        return [e for e in self.elements if role_of(e) in _FIELDS and not e.password and e.value.strip()
                and not _for_searching(e.name) and not _says(_ADDRESS, e.name)
                and (e.focused or _says(_MESSAGE, e.name) or _says(_ENVELOPE, e.name))][:5]

    def _window_line(self) -> str:
        return f"Window: {clean(self.window.title, 120)}" if self.window and self.window.title.strip() else "On the desktop."

    # typing

    def _type(self) -> Approval | None:
        a = self.action
        assert isinstance(a, Type)
        if a.id:
            wrong = [e for e in (self.target, self.at_point) if e and role_of(e) in _COMMANDS | {"link", "listitem"}]
            risk = self._spot(wrong) if wrong else None     # the click that comes first could press something
            if risk:
                return Approval(f'Press "{clean(risk.label, 40)}" in {self.name}?', self._around(risk), risk.yes, risk.kind)
        enters = a.enter or "\n" in a.text
        if (self._terminal() or self._run_box()) and a.text.strip() and commands.tame(a.text, self.task, self._may_open) \
                and not (self.box and self.box.value.strip() and self._run_box() and not a.clear):
            return None
        if self._terminal() or self._run_box():
            verb = "Run" if enters else "Type"
            return Approval(f"{verb} this in {self.name}?", shown(a.text), f"{verb} it", "run")
        old = self.box.value if self.box else ""
        sums = self.app in _CALCULATORS and re.fullmatch(r"[\d\s.,+*/^%()=x-]*", a.text)
        if a.clear and not old and not sums and (self.box is None or "unreadable" in self.box.state):
            return Approval(f"Replace everything in {self.name}?", "I can't read what's in there now.\n\n"
                            f"This takes its place: {shown(a.text) or 'nothing'}", "Replace it", "delete")
        if a.clear and len(old) >= 150:
            return Approval(f"Replace everything in this box in {self.name}?",
                            f"It holds: {shown(old)}…\n\nThis takes its place: {shown(a.text) or 'nothing'}",
                            "Replace it", "delete")
        if enters:
            return self._enter(set(), a.text)
        if a.text and not a.id and not is_field(self.focused) and (self.app in _MAILERS or self._mail_page() or self._in_the_dark()):
            return Approval(f"Type this in {self.name}?", "The cursor doesn't seem to be in a text box, so every letter may be a "
                            f"shortcut.\n{shown(a.text)}\n{self._window_line()}", "Type it", "step")
        return None

    def _then(self, a: Type) -> str:
        return "\n(and then Enter)" if a.enter else ""

    def _enter(self, held: set[str], typed: str) -> Approval | None:
        """What pressing Enter may set off here. typed is what gets typed first, if anything."""
        box, name = self.box, self.box.name if self.box else ""
        in_field = is_field(box)
        roomy = in_field and box is not None and (role_of(box) == "document" or box.rect.height >= 120)
        text = typed or (box.value if box and in_field else "")
        there = shown(text) + ("…" if not typed and len(text) >= 200 else "")
        already = box.value.strip() if typed and box and in_field and not getattr(self.action, "clear", False) else ""
        message = "\n".join(filter(None, (
            f"Already in the box: {shown(already)}{'…' if len(already) >= 200 else ''}" if already else "",
            f"{'New: ' if already else ''}{there}" if there else "Enter sends what is typed there.",
            f"Box: {clean(name, 80)}" if in_field and name.strip() else "", self._window_line())))
        if self._terminal() or self._run_box():
            return Approval(f"Press Enter in {self.name}?" if not typed else f"Run this in {self.name}?",
                            there or "It runs whatever is typed there.", "Run it", "run")
        if "ctrl" in held:
            if "shift" in held and (self.app in _START or self.explorer):
                return Approval("Run this as administrator?", there or self._window_line(), "Run it", "run")
            return Approval(f"Send this in {self.name}?", message, "Send it", "send")
        if self.app in _START:
            return self._open(text, typed=True) if text.strip() else None
        if box and in_field and (_says(_ADDRESS, name) or self.explorer and re.match("address", name, re.I)):
            return self._go(text)
        if in_field and self.app in _BROWSERS and (elsewhere := self._address(text)):
            return elsewhere                # some browsers don't say which box is the address bar
        if in_field and _for_searching(name):
            return None
        if in_field and re.search(r"\bcommands?\b", name, re.I):
            return Approval(f"Run this in {self.name}?", there or self._window_line(), "Run it", "run")
        if in_field and self.app in _MAILERS and _says(_MESSAGE, name):
            return Approval(f"Write this in {self.name}?", there or "Enter starts a new line, or sends it.", "Write it", "send")
        if self._chat() or in_field and _says(_MESSAGE, name):
            if held == {"shift"}:
                return None                 # a new line
            return Approval(f"Send this in {self.name}?", message, "Send it", "send")
        if box and re.fullmatch(r"[A-Z]{1,3}\d{1,7}", name.strip()) and role_of(box) in ("listitem", "dataitem", "cell", "edit"):
            formula = re.search(r"(?:^|[\n\t])[=+@-].*(?:\||webservice|hyperlink|importdata|importxml|importhtml|image\()", text, re.I)
            return Approval(f"Put this in {self.name}?", f"There is a formula in it that can reach out of the sheet.\n{there}",
                            "Put it in", "run") if formula else None         # a cell in a spreadsheet: Enter goes to the next one
        if self.app in _CALCULATORS and re.fullmatch(r"[\d\s.,+*/^%()=x-]*", text):
            return None
        if in_field and name.strip() and _odd(name):       # could be a message box for all we know
            return Approval(f"Press Enter in {self.name}?", there or self._window_line(), "Press it", "step")
        if typed and not roomy and (not in_field or not name.strip()) and (self._hunch() or _TALKS.search(self.task)):
            return Approval(f"Press Enter after this in {self.name}?", f"I can't tell what box this is.\n{message}", "Press it", "send")
        if box and not in_field and role_of(box):
            risk = self._spot([box]) or (_Risk("run", "Run it", box.name) if self._is_program(box.name) else None)
            if risk:
                return Approval(f'Press "{clean(risk.label, 40)}" in {self.name}?', self._around(risk), risk.yes, risk.kind)
            if role_of(box) in _COMMANDS | {"link", "tab", "tabitem"}:
                return None                 # Enter presses this one, and this one is fine
        button = self._default_button(roomy, in_field)
        if button:
            return Approval(f"Press Enter in {self.name}?", f'That may press "{clean(button.label, 60)}".\n'
                            + self._around(button), "Press it", button.kind)
        if self.explorer and not in_field:
            chosen = [e.name for e in self.elements if "selected" in e.state.split(", ") or e.state == "selected"]
            chosen_ones = [e for e in self.elements if e.name in chosen]
            program = next((e.name for e in chosen_ones if self._is_program(e.name) or self._could_be_program(e.name, e)), None)
            if program:
                return Approval(f'Open "{clean(program, 40)}"?', "This could be a program.", "Open it", "run")
        if box is None and not self.explorer and (self.unread or not self.dialog) and (self._hunch() or self._in_the_dark()):
            return self._blindly("Enter")
        return None

    def _chat(self) -> bool:
        return bool(_CHATS.match(self.app) or self.app in _BROWSERS and self.window and _says(_CHAT_PAGES, self.window.title))

    def _mail_page(self) -> bool:
        """In a mail program one letter can delete or archive something."""
        titles = [self.window.title if self.window else "", self.focused.name if self.focused else ""]
        return self.app in _BROWSERS and any(re.search(r"\b(?:gmail|inbox|outlook|mail)\b", title, re.I) for title in titles)

    def _in_the_dark(self) -> bool:
        """Nobody can say where a key goes, and it looks like the kind of window where one key decides something."""
        if self.focused is not None or not self.unread or self.window is None:
            return False
        rect = self.window.rect
        return self.kind == "#32770" or rect.width < 700 and rect.height < 500

    @property
    def _easy(self) -> bool:
        return self.settings.ask_before == "worst"

    def _may_open(self, link: str) -> bool:
        return backstage.opens(link, self.task, self._easy)

    def _blindly(self, key: str) -> Approval:
        idea = clean(getattr(self.action, "thought", ""), 200)
        why = "I can't read what's in this window." if self.unread else "I can't tell where the cursor is."
        return Approval(f"Press {key} in {self.name}?", "\n".join(filter(None, (why, f"My idea: {idea}" if idea else "", self._window_line()))),
                        "Press it", "step")

    def _default_button(self, roomy: bool, in_field: bool) -> _Risk | None:
        """The risky button Enter would press in a dialog or a form, if there is one."""
        if roomy and self.kind != "#32770":
            return None                     # more than one line fits, so Enter starts a new one
        for e in self.elements:
            if role_of(e) not in ("button", "splitbutton") or "disabled" in e.state:
                continue
            risk = None
            if self.dialog:
                risk = _label_risk(e.name, "button")
                if risk is None and any(r in _YES for r in _readings(e.name)):
                    risk = self._fine_print(e.name, e.rect)
            elif (in_field or self.focused is None) and _says(_SUBMITS, e.name):
                risk = _label_risk(e.name, "button")
            if risk:
                return risk
        return None

    def _go(self, text: str) -> Approval | None:
        """Enter in an address bar."""
        text = text.strip()
        if self.explorer:
            if commands.tame(text, self.task, self._may_open):
                return None
            shell = re.match(r"(?:cmd|command|powershell|pwsh|wt|bash|wsl|mshta|regedit|msiexec|rundll32|cscript|wscript)\b",
                             text, re.I)
            if shell or "://" in text or _PROGRAM.search(text) or re.search(r"\s[-/]\w", text):
                return Approval("Run this from the address bar?", shown(text), "Run it", "run")
            return None
        if re.fullmatch(r"(?:about|chrome|edge|brave|opera|vivaldi):(?://)?(?:blank|newtab|settings|history|downloads|extensions|bookmarks|favorites|version|gpu|apps)?/?", text, re.I):
            return None
        if re.match(r"(?:javascript|data|file|vbscript|about|chrome|edge|view-source):", text, re.I):
            return Approval(f"Open this in {self.name}?", shown(text), "Open it", "web")
        if asks := self._address(text):
            return asks
        return Approval(f"Search for this in {self.name}?", shown(text), "Search", "web") if len(text) > 300 and not self._easy else None

    def _address(self, text: str) -> Approval | None:
        """The question for a text that is an address, if it needs one."""
        text = text.strip()
        if re.fullmatch(r"\S+", text) and "@" not in text.split("/")[0] and (
                "://" in text or re.match(r"(?:[^/?#]+\.[^\W\d_]{2,}|\d+(?:\.\d+){3})(?:[:/?#]|$)", text)):
            return self._url(text if "://" in text else "https://" + text)
        return None

    # keys

    def _key(self) -> Approval | None:
        a = self.action
        assert isinstance(a, Key)
        held, key = _split(a.keys)
        in_field, pressed = is_field(self.focused), key_label(a.keys)
        if key == "enter":
            return self._enter(held, "") if held != {"alt"} or self._terminal() else None
        if self._terminal() or self._run_box():
            if _pastes(held, key):
                return Approval(f"Paste into {self.name}?", "I can't see what is on the clipboard.", "Paste it", "run")
            if _printable(held, key):
                return Approval(f'Type "{key}" into {self.name}?', "Keys go straight to a command line there.", "Type it", "run")
        if key == "space" and not held and self.focused and not in_field:
            risk = self._spot([self.focused])
            if risk:
                return Approval(f'Press "{clean(risk.label, 40)}" in {self.name}?', self._around(risk), risk.yes, risk.kind)
        if self.focused is None and held <= {"shift"} and (key == "space" or len(key) == 1):
            button = self._default_button(False, False) if key == "space" and self.dialog else None
            if button:
                return Approval(f"Press {pressed} in {self.name}?", f'That may press "{clean(button.label, 60)}".\n'
                                + self._around(button), "Press it", button.kind)
            guess = _label_risk(getattr(a, "thought", ""), "thought") if self.unread else None
            if guess or self._in_the_dark():
                asks = self._blindly(pressed)
                return Approval(asks.title, asks.detail, asks.yes, guess.kind if guess else asks.kind)
        removes = (key == "delete" and held <= {"shift"} or key == "d" and held == {"ctrl"} and (self.explorer or self.app in _MAILERS)
                   or key == "backspace" and held <= {"shift"} and self.focused is not None and not self.explorer
                   or self.app in _BROWSERS and (key == "#" or key == "3" and held == {"shift"}))      # "#" deletes in Gmail
        if removes and not in_field and self.app not in _CALCULATORS:
            chosen = [clean(e.name, 60) for e in self.elements if re.search(r"(?<!un)\bselected\b", e.state)]
            what = ", ".join(chosen[:5]) + (f" and {len(chosen) - 5} more" if len(chosen) > 5 else "")
            forever = "\nIt won't go to the Recycle Bin." if "shift" in held and key != "3" else ""
            return Approval(f"Press {pressed} in {self.name}?", "That deletes everything that is selected, also what isn't on screen."
                            + (f"\nOn screen: {what}." if what else "") + forever + f"\n{self._window_line()}", "Delete it", "delete")
        if key == "f4" and held == {"alt"} and self.desktop:
            return Approval("Press Alt+F4 on the desktop?", "That opens the window for shutting down.", "Press it", "system")
        if key == "s" and held == {"alt"} and self.app in _MAILERS:
            return Approval(f"Send this in {self.name}?", self._around(_Risk("send", "", "")), "Send it", "send")
        if len(key) == 1 and key.isalpha() and (held == {"alt"} or not held and not in_field):
            return self._letter(key, pressed)
        return None

    def _letter(self, key: str, pressed: str) -> Approval | None:
        """In an open menu or a dialog a single letter chooses something."""
        for e in self.elements:
            role = role_of(e)
            if key not in e.name.lower() or not (role == "menuitem" or role == "button" and self.dialog):
                continue
            risk = _label_risk(e.name, role, e.state) or (self._fine_print(e.name, e.rect) if role == "button" else None)
            if risk:
                return Approval(f"Press {pressed} in {self.name}?", f'That may choose "{clean(e.name, 60)}".\n'
                                + self._around(risk), "Press it", risk.kind)
        return None

    # the rest

    def _drag(self) -> Approval | None:
        a = self.action
        labels = [getattr(a, "label", ""), *(e.name for e in (self.target, self.at_point) if e)]
        into_bin = any(_says(_BIN, label) for label in labels)
        if into_bin or self.explorer and self.at_point and self._is_program(self.at_point.name):       # that opens it with the program
            what = clean(self.target.name if self.target and self.target.name else labels[0], 60)
            where = f' onto "{clean(self.at_point.name, 60)}"' if self.at_point and self.at_point.name else ""
            return Approval(f'Drag "{clean(what, 40)}" in {self.name}?', f"This moves {what}{where}.",
                            "Delete it" if into_bin else "Move it", "delete" if into_bin else "step")
        risk = _label_risk(labels[0], "described")
        return Approval(f'Drag "{clean(labels[0], 40)}" in {self.name}?', self._around(risk), "Drag it", risk.kind) if risk else None

    def _url(self, url: str) -> Approval | None:
        why = sites.doubts(url, self.task, self._easy)
        site = sites.site_of(url)
        return Approval(f"Open {clean(site, 60)}?" if site else "Open this address?", f"{why}\n{shown(url)}", "Open it", "web") if why else None

    def _open(self, name: str, typed: bool = False) -> Approval | None:
        """Opening a program by its name. Only what is installed can come of that, unless the name was typed into Windows itself."""
        for kind, pattern in _RISKY_APPS:
            if _says(pattern, name):
                return Approval(f'Open "{clean(name, 40)}"?', shown(name), "Open it", kind)
        if typed and (_COMMAND_LINE.search(name) or len(name) > 80) and not commands.tame(name, self.task, self._may_open):
            return Approval("Run this?", shown(name), "Run it", "run")
        return None

    def _terminal(self) -> bool:
        if is_terminal(self.app, self.kind):
            return True
        spots = (self.target, self.at_point) if isinstance(self.action, (Click, ClickAt)) else (self.box, self.at_point)
        return any(e is not None and role_of(e) in ("edit", "pane", "custom", "group") and _says(_CONSOLE, e.name)
                   and not _says(_MESSAGE, e.name) and not _for_searching(e.name) for e in spots)

    def _run_box(self) -> bool:
        title = self.window.title.strip().lower() if self.window else ""
        if title in _RUN_TITLES and (self.kind == "#32770" or self.app == "explorer"):
            return True
        return self.kind == "#32770" and self.app == "explorer" and any(
            role_of(e) in _FIELDS and re.match(r"\W*(?:open|öffnen|ouvrir|abrir|apri|openen)\W*$", e.name, re.I)
            for e in self.elements)


# --- little tools ---

def _split(keys: str) -> tuple[set[str], str]:
    parts = keys.split("+")
    return (set(parts[:-2]), "+") if keys.endswith("+") else (set(parts[:-1]), parts[-1])


def _printable(held: set[str], key: str) -> bool:
    return (len(key) == 1 or key == "space") and held <= {"shift"}


def _pastes(held: set[str], key: str) -> bool:
    return key == "v" and held in ({"ctrl"}, {"ctrl", "shift"}) or key == "insert" and held == {"shift"}
