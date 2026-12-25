"""Other languages: what has to work at once has to come out in words that the rest of Sky knows."""
import re

import pytest

from sky import config, dictation
from sky.brain.reflex import reflex
from sky.voice import address, mouth, tongues
from sky.voice.ears import Ears, clean
from sky.voice.tongues import TONGUES, english, is_english

OTHERS = [code for code in TONGUES if code != "en"]


KNOWS = {
    "yes": lambda t: address.reply(f"Sky, {t}", "Send it").kind == "yes", "no": lambda t: address.reply(t, "Send it").kind == "no", "stop": address.says_stop, "cancel": address.says_stop,
    "hold on": lambda t: address.says_wait(t) is True, "go on": lambda t: address.says_wait(t) is False, "send it": lambda t: address.reply(t, "Send it").kind == "yes",
    "keep listening": lambda t: address.keeps_listening(t) is True, "that's it": lambda t: address.keeps_listening(t, staying=True) is False, "thanks": lambda t: address.is_kind(t) == "thanks",
    "what did you say": lambda t: address.again(t) == "say", "copy that": lambda t: address.again(t) == "copy", "what can you do": address.wants_ideas, "dance": lambda t: address.dances(t) == "dance",
    "stop dancing": lambda t: address.dances(t) == "", "take dictation": dictation.starts, "read this to me": lambda t: bool(dictation.reads(t)), "snooze": lambda t: address.about_bell(t) == 300,
}
WRITES = {"new line": "line", "new paragraph": "line", "scratch that": "undo"}


def test_the_settings_know_the_same_languages():
    assert config.CHOICES["language"] == tuple(TONGUES)


@pytest.mark.parametrize("code", OTHERS)
def test_every_phrase_means_something_and_only_one_thing(code):
    tongue = TONGUES[code]
    phrases = [phrase for group in (tongue.says, tongue.writes) for listed in group.values() for phrase in listed.split(", ")]
    assert len(phrases) == len(set(phrases)) and all(phrase == phrase.strip().lower() for phrase in phrases)
    for wanted, listed in tongue.says.items():
        for phrase in listed.split(", "):
            assert english(f"{phrase.capitalize()}.", code).lower().rstrip(".") == wanted and english(f"Hey Sky, {phrase}!", code) == f"Sky, {wanted}.", phrase
    assert set(KNOWS) <= set(tongue.says) and set(tongue.writes) == set(WRITES)


@pytest.mark.parametrize("phrase", sorted(KNOWS))
def test_the_rest_of_sky_knows_the_english_for_it(phrase):
    assert KNOWS[phrase](phrase.capitalize() + "."), phrase


@pytest.mark.parametrize("phrase", ["Louder.", "Quieter.", "Mute.", "Pause the music.", "Next song."])
def test_these_need_no_brain(phrase):
    assert reflex(phrase, lambda name: "")
    assert all(phrase.lower().rstrip(".") in TONGUES[code].says for code in OTHERS)


@pytest.mark.parametrize("code", OTHERS)
def test_a_sentence_stays_as_it_was_said(code):
    for text in ("Sky, open Spotify.", "Das ist ein ganz normaler Satz.", "Ja, aber nur wenn es regnet."):
        assert english(text, code) == text


def test_dictation_only_translates_what_is_about_the_dictation():
    assert english("Ja.", "de", writing=True) == "Ja." and english("Vielen Dank.", "de", writing=True) == "Vielen Dank."
    assert english("Neuer Absatz.", "de", writing=True) == "New paragraph." and english("Das war's.", "de", writing=True) == "That's it." and english("Neue Zeile.", "de") == "Neue Zeile."
    writer = dictation.Writer()
    for phrase, wanted in WRITES.items():
        assert [what for what, _ in writer.take(english(TONGUES["fr"].writes[phrase].split(", ")[0].capitalize() + ".", "fr", writing=True))][0] in (wanted, "paragraph"), phrase


def test_which_model_and_which_language():
    assert (Ears("small.en").model, Ears("small.en", language="de").model, Ears("medium.en", language="de").model, Ears("turbo", language="fr").model, Ears("turbo").language) == ("small.en", "small", "small", "turbo", "en")
    assert Ears("small.en", language="klingon").language == "en"


@pytest.mark.parametrize("text, language, yes", [("Time's up: pizza", "de", False), ("Your pizza is done.", "de", True), ("Es ist jetzt zwölf Uhr in Berlin.", "de", False), ("I'm done with it.", "fr", True), ("C'est fait.", "fr", False),
                                                 ("Il volume è al trenta per cento.", "it", False), ("I couldn't find that file.", "nl", True), ("Spotify", "it", False), ("Whatever this is", "en", True)])
def test_who_reads_what(text, language, yes):
    assert is_english(text, language) == yes


def test_a_voice_that_speaks_the_language():
    voices = [mouth._Voice("Microsoft Zira - English (United States)", 1, "Female", "409"), mouth._Voice("Microsoft Katja - German (Germany)", 2, "Female", "407"),
              mouth._Voice("Microsoft Stefan - German (Germany)", 3, "Male", "407;9"), mouth._Voice("Microsoft Paulina - Spanish (Mexico)", 4, "Female", "80a")]

    def who(wanted, language): return (found := mouth._choose(voices, wanted, language)) and found.token
    assert (who("", "en"), who("", "de"), who("Microsoft Stefan - German (Germany)", "de"), who("Maeve", "de"), who("", "es"), who("", "fr")) == (1, 2, 3, 2, 4, None)


@pytest.mark.parametrize("text", ["Untertitel im Auftrag des ZDF für funk, 2017", "Sous-titres réalisés par la communauté d'Amara.org", "Subtítulos realizados por la comunidad de Amara.org", "¡Gracias por ver el video!", "Vielen Dank fürs Zuschauen!",
                                  "Sottotitoli creati dalla comunità Amara.org", "Legendas pela comunidade Amara.org", "Napisy stworzone przez społeczność Amara.org", "Tack för att ni tittade!", "Tak for at I så med!", "Merci d'avoir regardé cette vidéo !"])
def test_what_nobody_said(text):
    assert clean(text) == "" or re.search("dalla|przez", text) and clean(text) == ""


@pytest.mark.parametrize("text", ["Untertitel einschalten", "Vielen Dank", "Active los subtítulos", "Mets les sous-titres", "Napisy proszę", "Tack för hjälpen", "Merci de m'envoyer ça", "Texta Anna att jag kommer"])
def test_what_somebody_may_well_say(text):
    assert clean(text) == text


@pytest.mark.parametrize("code, said, goes", [
    ("de", "Ja, schick es ab.", "Yes, send it."), ("de", "Sky, ja, schick es ab!", "Sky, yes, send it."), ("es", "Sí, envíalo.", "Yes, send it."), ("fr", "Oui, envoie.", "Yes, send it."),
    ("de", "Ja, aber erst morgen.", "Ja, aber erst morgen."), ("nl", "Nee, stop.", "Nee, stop."), ("it", "No, basta.", "No, basta.")])
def test_two_things_in_one_breath(code, said, goes):
    assert english(said, code) == goes


def test_yes_send_it_is_a_yes():
    assert address.reply(english("Ja, schick es ab.", "de"), "Send it").kind == address.reply(english("Oui, envoie-le !", "fr"), "Send it").kind == "yes"


@pytest.mark.parametrize("code, wish, talk", [
    ("de", ["Mach das Fenster zu.", "Und jetzt spiel etwas Musik", "Kannst du das kleiner machen?", "Wie spät ist es?", "bitte öffne Spotify"], ["Das war aber schön gestern.", "Ich glaube, es regnet.", "Der Himmel ist blau."]),
    ("es", ["Abre Spotify", "Sube el volumen un poco", "¿Qué hora es?", "Quiero ver las fotos"], ["Ayer fue un buen día.", "Creo que va a llover."]),
    ("fr", ["Ouvre Spotify", "Et maintenant joue du jazz", "Quelle heure est-il ?", "Peux-tu fermer ça"], ["Il fait beau aujourd'hui.", "Je crois qu'il va pleuvoir."]),
    ("it", ["Apri Spotify", "Alza il volume", "Che ore sono?", "Vorrei vedere le foto"], ["Ieri era una bella giornata.", "Penso che pioverà."]),
    ("pt", ["Abre o Spotify", "Aumenta o som", "Que horas são?", "Quero ver as fotos"], ["Ontem foi um dia bonito.", "Acho que vai chover."]),
    ("nl", ["Open Spotify", "Zet het geluid harder", "Hoe laat is het?", "Kun je dat sluiten"], ["Gisteren was een mooie dag.", "Ik denk dat het gaat regenen."])])
def test_going_on_without_the_name(code, wish, talk):
    assert all(tongues.goes_on(said, code) for said in wish) and not any(tongues.goes_on(said, code) for said in talk)
    assert not tongues.goes_on(wish[0], "en")
