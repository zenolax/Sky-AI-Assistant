"""Languages besides English.

The speech model for them writes down about a hundred, and any good brain understands what it says. What is in here is the rest:
which language to listen for, because a few words are not enough to guess it; how our name sounds in it; which of Windows' voices to
talk with; and how people say yes, stop, louder and the like, which have to work at once and without a brain. Those become English
here, right behind the ears, so that nobody else has to know about it.

These are the ones in which it hears its name and short wishes reliably. Polish, Swedish, Danish and Norwegian were tried and left out,
because it got every second name wrong.
"""
from __future__ import annotations

import ctypes
import re
from typing import NamedTuple


class Tongue(NamedTuple):
    name: str               # as those write it who speak it
    english: str
    windows: int            # the lower ten bits of what Windows calls it
    hint: str               # what the speech model believes to have heard before, so that it knows how our name is spelled
    common: str             # words that show which language something is in
    says: dict[str, str]    # English: what they say, with commas between
    writes: dict[str, str]  # the same, but only while we take dictation


_EN = "the your you and that it it's with this are i'm you're done now what there here have don't can't minutes hours tomorrow today be at my if when all any i is to of for on in a an was not no can couldn't didn't will would one"
TONGUES = {
    "en": Tongue("English", "English", 0x09, " Sky, what's the time? Hey Sky, thank you. Sky.", _EN, {}, {}),
    "de": Tongue("Deutsch", "German", 0x07, " Sky, wie spät ist es? Hey Sky, danke. Sky.",
                 "der die das und ist nicht ich du es ein eine mit auf für von im den dem zu wie noch jetzt schon dein deine sind hat habe um uhr in was an will man sie wir kann", {
                     "yes": "ja, jawohl, klar, genau, ja bitte, mach das, einverstanden", "no": "nein, nee, nö, nein danke, lieber nicht", "stop": "stopp, halt, hör auf, aufhören, schluss",
                     "cancel": "abbrechen, brich ab, vergiss es", "hold on": "warte, warte mal, moment, moment mal, einen moment", "go on": "weiter, mach weiter, weitermachen",
                     "send it": "sende es, schick es, schick es ab, schick ab, abschicken, senden, absenden", "keep listening": "hör weiter zu, hör mir zu, bleib da",
                     "that's it": "das war's, das wars, das ist alles, fertig, ich bin fertig", "thanks": "danke, danke schön, dankeschön, vielen dank, danke dir",
                     "what did you say": "was hast du gesagt, wie bitte, sag das nochmal, sag das noch mal, wiederhole das, wiederhol das", "what can you do": "was kannst du, was kannst du alles, was kannst du tun, was kannst du machen, hilfe",
                     "copy that": "kopier das, kopiere das", "louder": "lauter, mach lauter, mach es lauter, mach mal lauter", "quieter": "leiser, mach leiser, mach es leiser, mach mal leiser",
                     "mute": "stumm, ton aus, stummschalten", "pause the music": "pausiere die musik, halt die musik an, stopp die musik", "next song": "nächstes lied, das nächste lied, nächster song, nächster titel",
                     "dance": "tanz, tanze, tanz mal, tanz für mich", "stop dancing": "hör auf zu tanzen", "take dictation": "diktat, nimm ein diktat auf, schreib mit, schreibe mit",
                     "read this to me": "lies das vor, lies mir das vor, lies vor", "snooze": "später, schlummern"},
                 {"new line": "neue zeile", "new paragraph": "neuer absatz", "scratch that": "streich das, streiche das"}),
    "es": Tongue("Español", "Spanish", 0x0a, " Sky, ¿qué hora es? Hola Sky, gracias. Sky.",
                 "el la los las y es un una con en para de que por del tu se ya está lo más son hay ahora a he", {
                     "yes": "sí, si, claro, vale, de acuerdo, sí por favor, hazlo", "no": "no gracias, mejor no", "stop": "para, alto, detente, basta, parar", "cancel": "cancela, cancelar, olvídalo, déjalo",
                     "hold on": "espera, espera un momento, un momento, un segundo", "go on": "sigue, continúa, adelante, continuar", "send it": "envíalo, mándalo, envíala, mándala, envía, enviar",
                     "keep listening": "sigue escuchando, escúchame, quédate", "that's it": "eso es todo, ya está, he terminado, nada más", "thanks": "gracias, muchas gracias, mil gracias",
                     "what did you say": "qué has dicho, qué dijiste, repítelo, repite eso, puedes repetir", "what can you do": "qué puedes hacer, qué sabes hacer, ayuda", "copy that": "copia eso, cópialo",
                     "louder": "más alto, más fuerte, sube el volumen", "quieter": "más bajo, baja el volumen", "mute": "silencio, silencia, quita el sonido", "pause the music": "pausa la música, para la música",
                     "next song": "siguiente canción, la siguiente canción", "dance": "baila", "stop dancing": "deja de bailar, para de bailar", "take dictation": "toma dictado, dictado, escribe lo que digo",
                     "read this to me": "léeme esto, lee esto", "snooze": "más tarde, luego"},
                 {"new line": "nueva línea", "new paragraph": "nuevo párrafo, punto y aparte", "scratch that": "borra eso, tacha eso"}),
    "fr": Tongue("Français", "French", 0x0c, " Sky, quelle heure est-il ? Hé Sky, merci. Sky.",
                 "le la les et est pas un une avec en pour de que du des ton ta tu il je c'est dans sur au sont y a on", {
                     "yes": "oui, ouais, d'accord, bien sûr, vas-y, oui s'il te plaît, fais-le", "no": "non, non merci, surtout pas", "stop": "arrête, arrête-toi, assez, ça suffit",
                     "cancel": "annule, annuler, laisse tomber, oublie", "hold on": "attends, attends un peu, un instant, une seconde, un moment", "go on": "continue, continuer, poursuis",
                     "send it": "envoie, envoie-le, envoie-la, envoyer, envoie le message", "keep listening": "continue d'écouter, continue à écouter, écoute-moi, reste là",
                     "that's it": "c'est tout, c'est bon, j'ai fini, terminé, ce sera tout", "thanks": "merci, merci beaucoup, merci bien",
                     "what did you say": "qu'est-ce que tu as dit, tu as dit quoi, répète, répète ça, pardon", "what can you do": "qu'est-ce que tu peux faire, que peux-tu faire, que sais-tu faire, aide",
                     "copy that": "copie ça, copie-le", "louder": "plus fort, monte le son, augmente le volume", "quieter": "moins fort, plus bas, baisse le son, baisse le volume", "mute": "coupe le son, muet, silence",
                     "pause the music": "mets la musique en pause, arrête la musique, coupe la musique", "next song": "chanson suivante, la chanson suivante, titre suivant", "dance": "danse",
                     "stop dancing": "arrête de danser", "take dictation": "prends une dictée, dictée, écris ce que je dis", "read this to me": "lis-moi ça, lis ça, lis ceci", "snooze": "plus tard"},
                 {"new line": "nouvelle ligne, à la ligne", "new paragraph": "nouveau paragraphe", "scratch that": "efface ça, supprime ça"}),
    "it": Tongue("Italiano", "Italian", 0x10, " Sky, che ore sono? Ehi Sky, grazie. Sky.",
                 "il la lo gli e è non un una con in per di che del della tuo tua si ho sono i le al adesso a no", {
                     "yes": "sì, si, certo, va bene, d'accordo, sì grazie, fallo", "no": "no grazie, meglio di no", "stop": "fermati, ferma, basta, smetti, smettila", "cancel": "annulla, lascia stare, lascia perdere",
                     "hold on": "aspetta, aspetta un attimo, un attimo, un momento, un secondo", "go on": "continua, vai avanti, prosegui", "send it": "invialo, mandalo, inviala, mandala, invia, manda",
                     "keep listening": "continua ad ascoltare, ascoltami, resta qui", "that's it": "è tutto, basta così, ho finito, nient'altro", "thanks": "grazie, grazie mille, molte grazie, ti ringrazio",
                     "what did you say": "cosa hai detto, che hai detto, ripeti, puoi ripetere", "what can you do": "cosa puoi fare, cosa sai fare, che cosa sai fare, aiuto", "copy that": "copialo, copia questo",
                     "louder": "più forte, più alto, alza il volume", "quieter": "più piano, più basso, abbassa il volume", "mute": "muto, togli l'audio, silenzio", "pause the music": "metti in pausa la musica, ferma la musica",
                     "next song": "prossima canzone, la prossima canzone, prossimo brano", "dance": "balla", "stop dancing": "smetti di ballare", "take dictation": "dettatura, scrivi sotto dettatura, scrivi quello che dico",
                     "read this to me": "leggimi questo, leggi questo, leggilo", "snooze": "più tardi, dopo"},
                 {"new line": "nuova riga, a capo", "new paragraph": "nuovo paragrafo", "scratch that": "cancella questo, cancellalo"}),
    "pt": Tongue("Português", "Portuguese", 0x16, " Sky, que horas são? Oi Sky, obrigado. Sky.",
                 "o a os as e é não um uma com em para de que do da seu sua está já são no na agora", {
                     "yes": "sim, claro, pode ser, está bem, tá bom, sim por favor, faz isso", "no": "não, não obrigado, não obrigada, melhor não", "stop": "para, pare, parar, chega", "cancel": "cancela, cancele, cancelar, esquece, deixa para lá, deixa pra lá",
                     "hold on": "espera, espere, espera um pouco, um momento, só um momento, um segundo", "go on": "continua, continue, continuar, prossiga", "send it": "envia, envie, enviar, manda, mande, pode enviar, pode mandar",
                     "keep listening": "continua ouvindo, continue ouvindo, continua a ouvir, me escuta, fica aí", "that's it": "é só isso, é tudo, só isso, terminei, acabei", "thanks": "obrigado, obrigada, muito obrigado, muito obrigada, valeu",
                     "what did you say": "o que você disse, o que disseste, repete, repita, pode repetir", "what can you do": "o que você pode fazer, o que você sabe fazer, o que podes fazer, ajuda", "copy that": "copia isso, copie isso",
                     "louder": "mais alto, aumenta o volume, aumente o volume", "quieter": "mais baixo, abaixa o volume, baixa o volume, diminui o volume", "mute": "mudo, sem som, tira o som, silêncio",
                     "pause the music": "pausa a música, pause a música, para a música", "next song": "próxima música, a próxima música", "dance": "dança", "stop dancing": "para de dançar, pare de dançar",
                     "take dictation": "ditado, anota o que eu digo, escreve o que eu digo", "read this to me": "lê isso para mim, lê isso, lê isto, leia isso", "snooze": "mais tarde, depois"},
                 {"new line": "nova linha", "new paragraph": "novo parágrafo", "scratch that": "apaga isso, apague isso"}),
    "nl": Tongue("Nederlands", "Dutch", 0x13, " Sky, hoe laat is het? Hé Sky, dank je. Sky.",
                 "de het een en is niet ik je met op voor van dat er nu jouw zijn om uur in of was", {
                     "yes": "ja, jazeker, graag, ja graag, doe maar, oké", "no": "nee, nee bedankt, nee dank je, liever niet", "stop": "hou op, ophouden, genoeg", "cancel": "annuleer, annuleren, laat maar, vergeet het",
                     "hold on": "wacht, wacht even, moment, een moment, momentje, even wachten", "go on": "ga door, ga verder, verder", "send it": "verstuur het, stuur het, verstuur, versturen, verzend het, verzenden",
                     "keep listening": "blijf luisteren, luister naar me, blijf hier", "that's it": "dat was het, dat is alles, klaar, ik ben klaar", "thanks": "bedankt, dank je, dank je wel, dankjewel, dank u",
                     "what did you say": "wat zei je, herhaal dat, zeg dat nog eens", "what can you do": "wat kun je, wat kan je, wat kun je doen, wat kan je doen", "copy that": "kopieer dat, kopieer dit",
                     "louder": "harder, zet het harder, luider", "quieter": "zachter, zet het zachter", "mute": "geluid uit, dempen", "pause the music": "pauzeer de muziek, stop de muziek",
                     "next song": "volgende nummer, volgend nummer, het volgende nummer, volgende liedje", "dance": "dans", "stop dancing": "stop met dansen", "take dictation": "dictaat, schrijf mee, schrijf op wat ik zeg",
                     "read this to me": "lees dit voor, lees voor", "snooze": "later, straks"},
                 {"new line": "nieuwe regel", "new paragraph": "nieuwe alinea", "scratch that": "schrap dat, streep dat door"}),
}


def of_windows() -> str:
    """The one in which Windows talks to this user, if it is among ours."""
    try:
        spoken = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3ff
    except (AttributeError, OSError):
        return "en"
    return next((code for code, tongue in TONGUES.items() if tongue.windows == spoken), "en")


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w'’-]+", " ", text.lower().replace("’", "'")).split())


def _turned(says: dict[str, str]) -> dict[str, str]:
    return {_plain(phrase): english for english, phrases in says.items() for phrase in phrases.split(", ")}


_SAYS = {code: _turned(tongue.says) for code, tongue in TONGUES.items()}
_WRITES = {code: _turned({key: tongue.says[key] for key in ("that's it", "send it", "stop") if key in tongue.says}) | _turned(tongue.writes) for code, tongue in TONGUES.items()}
_CALLED = re.compile(r"\W*(?:(?:hey|hi|hallo|hola|ol[áa]|oi|ehi|h[ée]|hej|hei|salut|ciao)\W+)?sky\b[^\w]*", re.I)


def english(text: str, language: str, writing: bool = False) -> str:
    """Yes, stop and the like in English, if that is all somebody said, with or without our name. Anything else stays as it is."""
    known = (_WRITES if writing else _SAYS).get(language)
    if not known:
        return text
    if meant := _meaning(text, known):
        return meant.capitalize() + "."
    if (name := _CALLED.match(text)) and (meant := _meaning(text[name.end():], known)):
        return f"Sky, {meant}."
    return text


def _meaning(text: str, known: dict[str, str]) -> str:
    """ "Ja, schick es ab" is two of them."""
    parts = [_plain(part) for part in re.split(r"[,;.!?]+", text)]
    return known.get(_plain(text), "") or (", ".join(known[part] for part in parts if part) if any(parts) and all(part in known for part in parts if part) else "")


# How a wish begins: orders by the beginnings of words, then what makes an order out of anything, and what asks.
_BEGINS = {
    "de": ("öffn mach schließ spiel stopp stell schalt zeig such find schreib schick send lies sag ruf start beend erinner weck setz dreh lösch kopier füg verschieb geh lad installier druck pausier übersetz erklär fass"
           " rechne nimm leg erstell wechsel scroll klick tipp hör warte bring gib hilf lass bearbeit änder speicher", "kannst du|könntest du|würdest du|ich möchte|ich will|ich brauche|lass uns",
           "was wer wie wo wann warum wieso weshalb welche welcher welches wieviel ist sind hat habe kann gibt wird"),
    "es": ("abr cierr cerr pon reproduc par páus paus muestr muéstr busc encuentr escrib escríb envi enví mand le lee léeme di dime llam inici empiez termin recuérd recuerd despiert sub baj borr elimin copi mueve ve"
           " descarg instal imprim traduc expli resum calcul cambi crea haz toma dame guard añad agreg quit activ desactiv enciend apag", "puedes|podrías|quiero|necesito|me gustaría|vamos a",
           "qué quién cómo dónde cuándo cuál cuáles cuánto cuánta cuántos es está son hay tiene por"),
    "fr": ("ouvr ferm lanc joue jou mets met arrêt montr cherch trouv écri envoi lis dis appell démarr rappell réveill baiss mont augment supprim copi dépla va vas télécharg install imprim tradui expliqu résum calcul"
           " chang crée cré fais fai prend donn ajout enregistr activ désactiv allum étein coup passe", "peux-tu|tu peux|pourrais-tu|est-ce que tu peux|je veux|je voudrais|j'aimerais|j'ai besoin",
           "que quel quelle quels quelles qui comment où quand pourquoi combien est-ce qu'est-ce c'est"),
    "it": ("apr chiud avvi riprodu mett suon ferm mostr cerc trov scriv invi mand legg di dimmi chiam inizi termin ricord svegli alz abbass cancell elimin copi spost vai scaric install stamp traduc spieg riassum calcol"
           " cambi crea fai fa prend dammi aggiung salv attiv disattiv accend spegn pass", "puoi|potresti|vorrei|voglio|ho bisogno|mi serve", "che cosa chi come dove quando perché quale quali quanto quanta quanti è c'è"),
    "pt": ("abr fech toc coloc põe ponh bot para paus mostr procur busc encontr escrev envi mand leia lê ler diz diga lig inici começ termin lembr acord aument baix abaix diminu apag exclu copi mov vai vá instal imprim"
           " traduz expli resum calcul mud troc crie cria faz faça peg dá dê adicion salv guard ativ desativ acend deslig pul", "podes|pode|você pode|poderia|quero|queria|gostaria|preciso",
           "o que qual quais quem como onde quando por porque quanto quanta quantos é está tem há"),
    "nl": ("open sluit speel stop zet toon laat zoek vind schrijf stuur verstuur lees zeg bel start beëindig herinner wek verhoog verlaag verwijder kopieer verplaats ga download installeer print vertaal leg vat bereken"
           " verander maak doe neem geef voeg sla bewaar activeer schakel pauzeer hervat help", "kun je|kan je|zou je|ik wil|ik wou|ik zou|mag ik", "wat wie hoe waar wanneer waarom welke hoeveel is zijn heeft"),
}
_FILLS = r"(?:(?:bitte|und|dann|jetzt|mal|also|ach|por|favor|y|entonces|ahora|alors|et|puis|maintenant|s'il|te|plaît|e|poi|adesso|ora|per|então|agora|en|dan|nu|ok|okay)\s+){0,3}"


def goes_on(text: str, language: str) -> bool:
    """Whether this sounds like something one says to an assistant, for words without our name in them. When we are in the middle of
    something for somebody, that is enough."""
    if language not in _BEGINS or len(text.split()) > 30:
        return False
    plain = re.sub(rf"^{_FILLS}", "", _plain(text))
    orders, asks, questions = _BEGINS[language]
    return bool(re.match(rf"(?:{asks})\b", plain)) or plain.startswith(tuple(orders.split())) or text.rstrip().endswith("?") and plain.partition(" ")[0] in questions.split()


def expected(language: str) -> str:
    """What people may say to a question, for the speech model: short words are hard to get."""
    says = TONGUES[language].says
    return " " + " ".join(says[key].split(", ")[0].capitalize() + "." for key in ("send it", "yes", "no", "stop", "cancel"))


def is_english(text: str, language: str) -> bool:
    """Whether to read this out in English. What we say ourselves is, and what the brain says is in the language it was asked in."""
    if language not in TONGUES or language == "en":
        return True
    words = _plain(text).split()
    return sum(word in _COMMON["en"] for word in words) > sum(word in _COMMON[language] for word in words)


_COMMON = {code: set(tongue.common.split()) for code, tongue in TONGUES.items()}
