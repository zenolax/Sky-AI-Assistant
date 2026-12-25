"""Waiting for its name: real (synthetic) voices, the real small model, a pretend microphone and a speech model that says
what the test tells it to. The recordings in sounds.npz were made with Kokoro (Apache 2.0)."""
import threading
import time
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("onnxruntime")
pytest.importorskip("faster_whisper")
from sky.voice import ears, wake  # noqa: E402
from sky.voice.ears import FRAME, RATE  # noqa: E402

from .test_voice import FakeSound, FakeWhisper, ear, noise  # noqa: E402, F401

SOUNDS = np.load(Path(__file__).with_name("sounds.npz"))


def said(name, level=1.0):
    return SOUNDS[name].astype("float32") / 32768 * level


def quiet(seconds):
    return noise(seconds, -66)


@pytest.fixture(scope="module")
def spotter():
    return wake._Spotter()


def notices(sound, spotter, detector):
    """What attention makes of a recording: [(what, seconds since the start, seconds they talked before the name)]."""
    attention, found = wake._Attention(detector, spotter), []
    for at in range(0, len(sound) - FRAME + 1, FRAME):
        if what := attention.feed(sound[at:at + FRAME]):
            found.append((what, round(at / RATE, 2), round(attention.lead, 2)))
    return found


@pytest.fixture
def detector():
    made = ears.Ears()
    made._load_detector()
    assert made._detector is not ears._Loudness
    return made._detector


@pytest.mark.parametrize("name, lead", [("sky", 0.45), ("sky_2", 0.45), ("sky_open", 0.45), ("sky_open_2", 0.45), ("hey_sky", 1.1), ("hey_sky_close", 1.1)])
@pytest.mark.parametrize("level", [1.0, 0.25])
def test_it_notices_its_name(spotter, detector, name, lead, level):
    found = notices(np.concatenate([quiet(1), said(name, level), quiet(2)]), spotter, detector())
    assert [what for what, *_ in found] == ["name", "end"]
    assert found[0][2] <= lead and found[0][1] < 1 + lead + 1.1, "soon, and it knows that it came first"


@pytest.mark.parametrize("name", ["pizza", "dinner"])
def test_other_talk_is_none_of_its_business(spotter, detector, name):
    assert [what for what, *_ in notices(np.concatenate([quiet(1), said(name), quiet(2)]), spotter, detector())] == ["end"]


def test_a_quiet_room_costs_nothing(spotter, detector, monkeypatch):
    monkeypatch.setattr(wake._Spotter, "feed", lambda *_: pytest.fail("nobody is talking"))
    assert notices(quiet(5), spotter, detector()) == []


def test_it_does_not_matter_where_the_sound_was_cut(spotter):
    """The small model hears the same whether the sound comes in one piece or in crumbs."""
    sound, best = np.concatenate([quiet(.5), said("sky"), quiet(1)]), []
    for step in (FRAME, 160, 4000):
        spotter.reset()
        best.append(max(spotter.feed(sound[at:at + step]) for at in range(0, len(sound), step)))
    assert max(best) - min(best) < 0.01 and best[0] > wake.LIKE


class Company:
    """Somebody in the room: a Wake with a pretend microphone, and what it called out."""

    def __init__(self, ear, sound, hears, speed=4.0, busy=lambda: False):  # noqa: F811
        self.calls, self.wanted, self.wishes, self.troubles, self.noticed = [], [], [], [], []
        ear.card.sound, ear.card.speed = sound, speed
        ear._whisper.transcribe = lambda sound, **_: (iter([Said(hears.pop(0) if hears else "")]), None)
        self.frames, real = 0, wake._Attention

        class Counting(real):
            def feed(mine, frame):
                self.frames += 1
                return real.feed(mine, frame)

            def rest(mine):
                self.frames += 1
                real.rest(mine)
        wake._Attention = Counting
        self._undo = lambda: setattr(wake, "_Attention", real)
        self.wake = wake.Wake(ear, busy, lambda since, words: (self.wanted.append(words), self.calls.append(since)), self.wishes.append,
                              self.troubles.append, lambda: self.noticed.append(len(hears)))

    def heard(self):
        return self.frames * FRAME / RATE

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.wake.close()
        self._undo()
        until(lambda: not any(t.name == "wake" for t in threading.enumerate()))


def over(room, seconds):
    """Wait until that much of the sound has been listened to."""
    until(lambda: room.heard() >= seconds, 20)


class Said:
    no_speech_prob, avg_logprob, compression_ratio = 0.01, -0.1, 1.0

    def __init__(self, text):
        self.text = text


def until(what, seconds=5.0):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.01)


def test_called_in_one_breath(ear):  # noqa: F811
    """It tells where the call began, and listening from there gets all of it."""
    with Company(ear, np.concatenate([quiet(2), said("sky_open"), quiet(9)]), [" Sky, op", " Sky, open Spotify."]) as room:
        until(lambda: room.calls)
        assert 1.4 * RATE < room.calls[0] < 2.3 * RATE
        assert ear.hear(since=room.calls[0]) == "Sky, open Spotify." and len(ear.card.opened) == 1
        assert room.wishes == [] and len(room.calls) == 1
        assert room.wanted == ["Op"] and room.noticed == [2], "it looks up before it knows what was said"


def test_called_and_only_understood_at_the_end(ear):  # noqa: F811
    """A name that was cut in half can be hard to understand. Then the whole sentence decides, or just the name on its own."""
    for words, calls, wishes in ((" Sky, open Spotify.", 0, ["Open Spotify."]), (" Sky.", 1, []), (" The sky is blue.", 0, [])):
        with Company(ear, np.concatenate([quiet(1), said("sky_open"), quiet(9)]), [" Scop", words]) as room:
            over(room, 6)
            assert (len(room.calls), room.wishes) == (calls, wishes)
            assert room.wanted == [""] * calls


def test_in_a_hurry_it_does_not_think_twice(ear, monkeypatch):  # noqa: F811
    ear.load()
    monkeypatch.setattr(ear, "_quick", lambda sound, hint: None)
    ear._whisper.transcribe = lambda sound, **_: (iter([Said(" The long way.")]), None)
    assert ear.understand(quiet(1), threading.Event(), hurry=True).result(5) == ""
    assert ear.understand(quiet(1), threading.Event()).result(5) == "The long way."


def test_the_sky_is_not_a_call(ear):  # noqa: F811
    with Company(ear, np.concatenate([quiet(1), said("the_sky"), quiet(1), said("pizza"), quiet(9)]), [" The sky is", " The sky is really blue today."]) as room:
        over(room, 9)
        assert room.calls == [] and room.wishes == []


def test_a_wish_with_the_name_at_the_end(ear):  # noqa: F811
    """"He painted a red sky" sounds the same to the small model as "open the window, Sky"; the words decide."""
    for words, wish in ((" Open the window, Sky.", ["Open the window"]), (" He painted a red sky over the sea.", [])):
        with Company(ear, np.concatenate([quiet(1), said("red_sky"), quiet(9)]), [words, words]) as room:
            over(room, 5.5)
            assert room.calls == [] and room.wishes == wish


def test_following_up_without_the_name(ear):  # noqa: F811
    for follows, words, wish in ((True, " And close it again.", ["And close it again."]), (True, " I want pizza.", []), (False, " And close it again.", [])):
        with Company(ear, np.concatenate([quiet(1), said("pizza"), quiet(9)]), [words]) as room:
            follows and room.wake.follow(5)
            over(room, 6)
            assert room.wishes == wish


def test_it_minds_its_own_business_while_somebody_listens_or_talks(ear):  # noqa: F811
    with Company(ear, np.concatenate([quiet(1), said("sky_open"), quiet(9)]), [" Sky, open", " Sky, open"], busy=lambda: True) as room:
        over(room, 5)
        assert room.calls == []


def test_no_microphone_is_said_once_and_tried_again(ear):  # noqa: F811
    from .test_voice import PortAudioError
    ear.card.refuse = lambda way: PortAudioError("no", -9997)
    with Company(ear, quiet(1), []) as room:
        until(lambda: room.troubles)
        time.sleep(0.3)
        assert len(room.troubles) == 1 and "won't start" in room.troubles[0]


def test_a_hiccup_of_the_microphone_is_no_reason_to_stop_listening(ear, caplog):  # noqa: F811
    """When a call or a screen share begins, there may be no sound for a moment. That made it deaf for a whole minute."""
    ear.card.hiccup = (1.0, .7)
    with Company(ear, np.concatenate([quiet(2), said("sky_open"), quiet(9)]), [" Sky, op", " Sky, open Spotify."]) as room:
        until(lambda: room.calls)
        assert room.wanted == ["Op"] and room.troubles == [] and len(ear.card.opened) == 1
    assert "failed" not in caplog.text


def test_whatever_goes_wrong_it_listens_again_soon(ear, monkeypatch):  # noqa: F811
    waits, real = [], wake.Wake._attend

    def attend(mine):
        waits.append(time.monotonic())
        if len(waits) < 3:
            raise TypeError("a mistake")
        real(mine)
    monkeypatch.setattr(wake.Wake, "_attend", attend)
    with Company(ear, quiet(60), [], speed=1.0):
        until(lambda: ear.card.live == 1, 15)
    assert len(waits) == 3 and waits[2] - waits[0] < 13


def test_another_microphone_is_noticed(ear, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ears, "changes_show", lambda: True)
    with Company(ear, quiet(60), [], speed=1.0) as room:
        until(lambda: ear.card.live == 1)
        ear.card.devices.append(("New one", 1, 1))
        until(lambda: len(ear.card.opened) == 2 and ear.card.restarts == 1, 6)
        assert room.troubles == []


# --- while we are talking ---

class OurVoice:
    """The echo canceller as the ears see it, with the room already taken care of."""

    def __init__(self, heard=True):
        self.around, self.ours, self.says_it, self.heard, self.spotter = True, False, False, heard, None

    def clean(self, frame, _clock):
        return frame

    def rest(self):
        pass


class Over:
    """Somebody talks while we do. One frame after the other, so nothing depends on how fast this computer is."""

    def __init__(self, spotter, detector, monkeypatch, hears, heard=True, follow=0.0, anything=False):
        self.now, self.holds, self.asked, self.hears = 50.0, [], [], hears
        monkeypatch.setattr(wake.time, "monotonic", lambda: self.now)
        w = self.wake = object.__new__(wake.Wake)
        w._echo, w._ear, w._over, w._on_notice, w._on_hold = OurVoice(heard), None, threading.Event(), lambda: None, lambda on: self.holds.append((round(self.now - 50, 1), on))
        w._follow_until, w._anything = 0.0, False
        follow and w.follow(follow, anything)
        w._words = lambda attention, hurry=False, since=0.0: (self.asked.append((round(self.now - 50, 1), hurry, len(attention.sound(since)) / RATE)), hears.pop(0) if hears else "")[1]
        self.attention = wake._Attention(detector(), spotter)
        self.chat = wake._Chat(w, self.attention)

    def hear(self, sound):
        """What comes of it, and when."""
        for at in range(0, len(sound) - FRAME + 1, FRAME):
            self.now += FRAME / RATE
            if got := self.wake._hear(self.attention, self.chat, sound[at:at + FRAME], self.now, self.now < self.wake._follow_until):
                return got, round(self.now - 50, 1)
        return None, None


@pytest.fixture
def over_us(spotter, detector, monkeypatch):
    return lambda *hears, **more: Over(spotter, detector, monkeypatch, list(hears), **more)


def test_its_name_stops_it_in_the_middle_of_a_word(over_us):
    room = over_us("Sky, open")
    got, at = room.hear(np.concatenate([quiet(1), said("sky_open"), quiet(2)]))
    assert got == ("Open", False, True) and [on for _t, on in room.holds] == [True], "it stays quiet, and whoever listens next gets the rest"
    assert room.holds[0][0] < 2 and at < room.holds[0][0] + 0.5 and room.asked[0][1] is True


def test_it_goes_on_when_that_was_nothing(over_us):
    room = over_us("This guy is great.")
    got, _at = room.hear(np.concatenate([quiet(1), said("sky"), quiet(3)]))
    assert got is None and [on for _t, on in room.holds] == [True, False] and room.holds[1][0] - room.holds[0][0] < 0.6


def test_half_a_word_is_no_answer_yet(over_us):
    """Hurried, it understood nothing. So it waits for the end of the sentence, quietly."""
    room = over_us("", "Sky, open Spotify.")
    got, _at = room.hear(np.concatenate([quiet(1), said("sky_open"), quiet(3)]))
    assert got == ("Open Spotify.", True, True) and [on for _t, on in room.holds] == [True] and [hurry for _t, hurry, _s in room.asked] == [True, False]
    room = over_us("", "")
    assert room.hear(np.concatenate([quiet(1), said("sky_open"), quiet(3)]))[0] is None and [on for _t, on in room.holds] == [True, False]


def test_it_does_not_answer_to_itself(over_us):
    for name in ("ours", "says_it"):
        room = over_us("Sky, open Spotify.")
        setattr(room.wake._echo, name, True)
        assert room.hear(np.concatenate([quiet(1), said("sky_open"), quiet(3)]))[0] is None and room.holds == [] and room.asked == []


def test_with_headphones_any_word_stops_it(over_us):
    """Nobody else can be talking then, and words count anyway while it works."""
    room = over_us("And close it again.", heard=False, follow=60)
    got, _at = room.hear(np.concatenate([quiet(1), said("pizza"), quiet(3)]))
    assert got == ("And close it again.", True, True) and [on for _t, on in room.holds] == [True] and room.holds[0][0] < 2.1
    room = over_us("I had pizza yesterday.", heard=False, follow=60)
    assert room.hear(np.concatenate([quiet(1), said("pizza"), quiet(3)]))[0] is None and [on for _t, on in room.holds] == [True, False]
    for heard, follow in ((True, 60), (None, 60), (False, 0)):      # from a loudspeaker it could be us, or somebody else in the room
        room = over_us("And close it again.", heard=heard, follow=follow)
        assert room.hear(np.concatenate([quiet(1), said("pizza"), quiet(3)]))[0] is None and room.holds == []


def test_it_does_not_wait_forever(over_us, monkeypatch):
    room = over_us("")
    monkeypatch.setattr(wake._Attention, "feed", lambda self, frame, real=wake._Attention.feed: real(self, frame) if self.length * FRAME < 1.5 * RATE else "")
    room.hear(np.concatenate([quiet(1), said("sky_open"), quiet(9)]))
    assert [on for _t, on in room.holds] == [True, False] and wake.PATIENCE <= room.holds[1][0] - room.holds[0][0] < wake.PATIENCE + 0.2


def test_when_we_are_done_talking_it_lets_go(over_us):
    room = over_us("")
    room.hear(np.concatenate([quiet(1), said("sky")]))
    assert [on for _t, on in room.holds] == [True]
    room.wake._echo.around = False
    room.hear(quiet(.2))
    assert [on for _t, on in room.holds] == [True, False]
