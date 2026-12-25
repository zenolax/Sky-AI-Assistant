"""Dictation: what the spoken words mean, and what gets typed."""
import threading
import time

import pytest

from sky.control import Control
from sky.contracts import DesktopError
from sky.dictation import Dictation, Writer, joined, prose, reads, starts


@pytest.mark.parametrize("said, yes", [
    ("Take dictation.", True), ("Can you take a dictation, please?", True), ("start dictating", True), ("Dictate.", True), ("dictation mode", True), ("Type what I say.", True), ("Write down what I'm saying", True),
    ("let me dictate a message", True), ("start voice typing", True), ("type as I talk", True), ("stop dictation", False), ("write a poem about what I say", False), ("type hello", False), ("what is dictation", False),
    ("open the dictation app", False), ("", False)])
def test_who_wants_to_dictate(said, yes):
    assert starts(said) == yes


@pytest.mark.parametrize("said, what", [
    ("Read this to me.", "selection"), ("read that out loud", "selection"), ("Can you read me the selected text?", "selection"), ("read what I've highlighted", "selection"), ("read this paragraph aloud", "selection"),
    ("read this page to me", "page"), ("Read the article out loud, please.", "page"), ("read me the whole page", "page"), ("read this email to me", "page"), ("read my clipboard", "clipboard"), ("read what I just copied", "clipboard"),
    ("read this and tell me what it's about", ""), ("read my mail", ""), ("read documents/todo.txt", ""), ("what does this say", ""), ("read", ""), ("", "")])
def test_what_to_read_out(said, what):
    assert reads(said) == what


@pytest.mark.parametrize("said, steps", [
    ("Hello there.", [("type", "Hello there.")]),
    ("Hello comma Nora", [("type", "Hello, Nora")]), ("How are you question mark?", [("type", "How are you?")]), ("Stop it, exclamation point.", [("type", "Stop it!")]), ("Question mark?", [("type", "?")]),
    ("I need this period Then we'll see full stop", [("type", "I need this. Then we'll see.")]), ("It was a long period of time.", [("type", "It was a long period of time.")]),
    ("You forgot a comma there.", [("type", "You forgot a comma there.")]), ("Period dramas are great.", [("type", "Period dramas are great.")]),
    ("Dear Nora, new line, thanks for the cake.", [("type", "Dear Nora,"), ("line", ""), ("type", "Thanks for the cake.")]),
    ("Milk, new line, eggs, new line, bread", [("type", "Milk"), ("line", ""), ("type", "Eggs"), ("line", ""), ("type", "Bread")]),
    ("See you there. New paragraph. Bring a coat.", [("type", "See you there."), ("line", ""), ("line", ""), ("type", "Bring a coat.")]),
    ("New line.", [("line", "")]), ("They have a new line of shoes.", [("type", "They have a new line of shoes.")]),
    ("She said open quote never mind close quote and left.", [("type", "She said “never mind” and left.")]), ("I love it, fire emoji.", [("type", "I love it 🔥")]), ("thumbs up emoji", [("type", "👍")]),
    ("Scratch that.", [("undo", "")]), ("delete that", [("undo", "")]), ("Press enter.", [("enter", "")]), ("Send it.", [("enter", "")]), ("See you at eight. Press enter.", [("type", "See you at eight."), ("enter", "")]),
    ("Stop dictation.", [("end", "")]), ("That's it.", [("end", "")]), ("Okay, that's all, thanks.", [("end", "")]), ("I'm done.", [("end", "")]), ("Stop.", [("end", "")]),
    ("And that's how it ends. Stop dictating.", [("type", "And that's how it ends."), ("end", "")]), ("That's it for the first chapter of the book.", [("type", "That's it for the first chapter of the book.")]),
    ("Send it to me by Friday.", [("type", "Send it to me by Friday.")])])
def test_what_the_words_mean(said, steps):
    assert Writer().take(said) == steps


@pytest.mark.parametrize("before, text, whole", [
    ("", "Hello.", "Hello."), (".", "And then?", " And then?"), (",", "And then?", " and then?"), ("d", "But not me.", " but not me."), ("d", "London is big.", " London is big."), (" ", "Hello", "Hello"), ("\n", "And so", "And so"),
    ("u", "?", "?"), ("(", "Or not", "or not"), ("d", "I'm here", " I'm here")])
def test_how_two_pieces_go_together(before, text, whole):
    assert joined(before, text) == whole


def test_what_is_worth_reading_out():
    page = "Home\nNews\nSign in\nThe owl that came back\nBy Nora Lind\nAn owl that had been missing for three years was found on Tuesday in a barn.\nIt was asleep.\nNobody knows where it went.\nShare\nRelated articles\n© 2026"
    assert prose(page) == "An owl that had been missing for three years was found on Tuesday in a barn.\nNobody knows where it went."
    assert prose("Milk\neggs\nbread") == "Milk eggs bread", "a short list is all there is, so that's it"


class Ears:
    def __init__(self, *said): self.said = said
    def on_and_on(self, level, cancel, enough, silence, since=None):
        self.since = since
        for text in self.said:
            if cancel.is_set():
                return
            yield text


class Page:
    """A window that takes text."""
    def __init__(self): self.text, self.secret, self.moved = "", False, False
    def dictate(self, text, last=""):
        if self.secret:
            raise DesktopError("That's a password box, and only you fill those in.")
        text = joined(last, text)
        self.text += text
        return text
    def ready_to_write(self): self.ready = True
    def end_line(self, send): self.text += "[sent]" if send else "\n"
    def take_back(self, text):
        if self.moved:
            return False
        assert self.text.endswith(text)
        self.text = self.text[:-len(text)]
        return True


def written(*said, page=None):
    page, over, words, control = page or Page(), threading.Event(), [], Control()
    end = []
    one = Dictation(Ears(*said), page, control, lambda level: None, words.append, lambda *why: (end.append(why), over.set()), 4711)
    assert over.wait(3) and not control.running
    return page.text, end[0], one, words


def test_a_letter():
    text, end, one, words = written("Dear Nora comma", "New line.", "The cake was great.", "And the coffee was cold.", "Scratch that.", "And so was the coffee.", "Thank you", "exclamation mark", "That's it.", "never typed")
    assert text == one.text == "Dear Nora,\nThe cake was great. And so was the coffee. Thank you!" and end == ("", "")
    assert words[-1] == "!" and "Took that back" in words


def test_a_mark_said_after_a_guess():
    assert written("How are you.", "Question mark.")[0] == "How are you?"


def test_nothing_is_taken_back_once_the_cursor_may_be_elsewhere():
    page = Page()
    page.moved = True
    assert written("One.", "Scratch that.", "Two.", page=page)[0] == "One. Two."


def test_sending_a_message():
    assert written("See you at eight.", "Send it.", "Bring wine.")[0] == "See you at eight.[sent]Bring wine."


def test_a_password_box_ends_it():
    page = Page()
    page.secret = True
    text, end, one, _ = written("hunter two", page=page)
    assert text == "" and end == ("That's a password box, and only you fill those in.", "") and page.ready
    assert one.text == "hunter two", "they can still copy what they said"


@pytest.mark.parametrize("said, text, wish", [("Sky, what's 15% of 80?", "One.", "What's 15% of 80?"), ("Sky, new line.", "One.\n", ""), ("Sky, stop.", "One.", ""), ("Sky, that's it.", "One.", ""),
                                               ("The sky is blue today.", "One. The sky is blue today.", "")])
def test_its_name_in_the_middle(said, text, wish):
    found, end, *_ = written("One.", said)
    assert (found, end) == (text, ("", wish))


def test_stopping_at_once():
    class Slow(Ears):
        def on_and_on(self, level, cancel, enough, silence, since=None):
            yield "One."
            cancel.wait(3)
    over, page = threading.Event(), Page()
    one = Dictation(Slow(), page, Control(), lambda level: None, lambda words: None, lambda *why: over.set())
    end = time.monotonic() + 3
    while not page.text and time.monotonic() < end:
        time.sleep(.005)
    one.stop()
    assert over.wait(1) and page.text == "One."


@pytest.mark.parametrize("heard, written", [
    ("She has her period.", "She has her period."), ("He has colon cancer.", "He has colon cancer."), ("Is that right? Question mark.", "Is that right?"), ("How are you. Question mark.", "How are you?"),
    ("The waiting period is over.", "The waiting period is over."), ("There is a grace period", "There is a grace period"), ("He lives in Rome, period. She doesn't.", "He lives in Rome. She doesn't."),
    ("Three things colon milk, eggs and bread.", "Three things: milk, eggs and bread."), ("My colon hurts.", "My colon hurts."), ("What a day! Exclamation mark!", "What a day!"), ("I like it period", "I like it.")])
def test_a_mark_or_only_a_word(heard, written):
    assert Writer().take(heard) == [("type", written)]
