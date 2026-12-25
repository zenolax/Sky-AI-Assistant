"""Our own voice, taken out of what the microphone hears, and made faster or slower. The recordings are from sounds.npz."""
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
from sky.voice import echo  # noqa: E402
from sky.voice.echo import RATE, Echo  # noqa: E402
from sky.voice.tempo import Tempo  # noqa: E402

SOUNDS = np.load(Path(__file__).with_name("sounds.npz"))
FRAME = 512


def said(name, level=1.0):
    return SOUNDS[name].astype("float32") / 32768 * level


def loud(sound):
    return 10 * np.log10(float((sound ** 2).mean()) + 1e-12)


OURS = np.concatenate([said("dinner"), said("pizza"), said("dinner")])[:7 * RATE]


def room(seed=1):
    """What a small loudspeaker on a desk does to a sound on its way to the microphone."""
    dice, n = np.random.default_rng(seed), int(.3 * RATE)
    way = dice.normal(0, .05, n) * np.exp(-np.arange(n) / RATE / .05)
    way[0], way[90], way[230] = .6, .25, -.2
    return way.astype("float32")


class Company:
    """A loudspeaker, a room and a microphone, on a clock that the test turns."""

    def __init__(self, monkeypatch, way=None, delay=.12, seed=1):
        self.now, self.echo, self.way, self.delay = 100.0, Echo(), room(seed) if way is None else way, delay
        monkeypatch.setattr(echo.time, "monotonic", lambda: self.now)

    def talk(self, ours, theirs=None, at=0.0, held=None):
        """Play it, with somebody else saying something at some point. Returns what the microphone heard, and that without us.
        held: from when to when we wait in the middle."""
        gap = round((held[1] - held[0]) * RATE) if held else 0
        cut = round(held[0] * RATE) if held else len(ours)
        air = np.concatenate([ours[:cut], np.zeros(gap, "float32"), ours[cut:]])
        lag = round(self.delay * RATE)
        mic = np.zeros(len(air) + lag + RATE, "float32")
        heard = np.convolve(air, self.way)
        mic[lag:lag + len(heard)] += heard[:len(mic) - lag]
        if theirs is not None:
            mic[round(at * RATE):round(at * RATE) + len(theirs)] += theirs
        mic += np.random.default_rng(3).normal(0, 3e-4, len(mic)).astype("float32")
        self.echo.begin(RATE)
        self.echo.play(ours)
        began, out, waits, over = self.now, [], False, False
        for n in range(0, len(mic) - FRAME, FRAME):
            self.now = began + (n + FRAME) / RATE
            t = self.now - began
            if held and (held[0] <= t < held[1]) != waits:
                waits = not waits
                self.echo.pause(waits)
            if not waits and t < len(air) / RATE:
                self.echo.at(min(t - (gap / RATE if held and t >= held[1] else 0), len(ours) / RATE))
            elif not over and t >= len(air) / RATE:
                over = True
                self.echo.end()
            out.append(self.echo.clean(mic[n:n + FRAME], self.now) if self.echo.around else mic[n:n + FRAME])
        self.now += 1
        self.echo.rest()
        out = np.concatenate(out)
        return mic[:len(out)], out


def quieter(mic, out, since, until):
    part = slice(round(since * RATE), round(until * RATE))
    return loud(mic[part]) - loud(out[part])


def test_it_learns_what_we_sound_like_here(monkeypatch):
    here = Company(monkeypatch)
    mic, out = here.talk(OURS)
    assert quieter(mic, out, 1, 7) > 12 and quieter(mic, out, .3, .9) > 5
    assert here.echo._best is not None
    first = quieter(mic, out, .1, .6)
    here.delay += .013                                      # the clocks never agree to the millisecond
    mic, out = here.talk(OURS)
    assert quieter(mic, out, .45, .95) > max(first, 10), "it knows the room by now"


def test_somebody_else_stays_as_loud_as_they_are(monkeypatch):
    here, word = Company(monkeypatch), said("sky", .5)
    _mic, alone = here.talk(OURS)
    mic, both = here.talk(OURS, word, at=2.5)
    part = slice(round(2.5 * RATE), round(2.5 * RATE) + len(word))
    assert abs(loud(both[part]) - loud(word)) < 4 and loud(alone[part]) < loud(word) - 12
    assert np.corrcoef(both[part][:-256], np.roll(word, 256)[:-256])[0, 1] > .75, "it comes a sixteenth of a second later, and is the same"


def test_when_we_wait_in_the_middle_nothing_is_taken_away(monkeypatch):
    here, word = Company(monkeypatch), said("sky_open", .4)
    here.talk(OURS)
    mic, out = here.talk(OURS, word, at=2.9, held=(2.5, 6.0))
    part = slice(round(2.9 * RATE), round(2.9 * RATE) + len(word))
    assert abs(loud(out[part]) - loud(word)) < 2
    assert quieter(mic, out, 7.5, 10) > 10, "and it finds its way back when we go on"


def test_with_headphones_it_leaves_everything_alone(monkeypatch):
    here, word = Company(monkeypatch, way=np.zeros(8, "float32")), said("sky", .5)
    heard = []
    monkeypatch.setattr(Echo, "rest", lambda self: heard.append(self.heard))
    mic, out = here.talk(OURS, word, at=2.5)
    assert heard[-1] is False and not here.echo.ours
    part = slice(round(2.5 * RATE), round(2.5 * RATE) + len(word))
    assert abs(loud(out[part]) - loud(word)) < 2


def test_it_knows_when_it_was_us(monkeypatch):
    here, ours = Company(monkeypatch), []
    real = Echo.clean
    monkeypatch.setattr(Echo, "clean", lambda self, *a: (real(self, *a), ours.append(self.ours))[0])
    here.talk(OURS, said("sky", .5), at=4.0)
    at = lambda seconds: ours[round(seconds * RATE / FRAME)]
    assert at(3.0) and at(3.8) and not at(4.6)


# --- faster and slower ---

@pytest.mark.parametrize("speed", [.7, .9, 1.25, 1.7])
def test_faster_is_shorter_and_not_higher(speed):
    sound = np.interp(np.arange(int(len(OURS) * 1.5)) / 1.5, np.arange(len(OURS)), OURS).astype("float32")      # at 24 kHz
    tempo = Tempo(24000, speed)
    out = np.concatenate([*(tempo.feed(sound[n:n + 1920]) for n in range(0, len(sound), 1920)), tempo.finish()])
    assert len(out) / len(sound) == pytest.approx(1 / speed, rel=.01)
    assert abs(loud(out) - loud(sound)) < 1 and np.abs(np.diff(out)).max() <= 1.15 * np.abs(np.diff(sound)).max()

    def pitch(x):
        found = []
        for n in range(0, len(x) - 1200, 600):
            part = x[n:n + 1200] - x[n:n + 1200].mean()
            if (part ** 2).mean() > 1e-3:
                match = np.correlate(part, part, "full")[1199:]
                best = 60 + int(match[60:300].argmax())
                found += [24000 / best] if match[best] > .5 * match[0] else []
        return np.median(found)
    assert pitch(out) == pytest.approx(pitch(sound), rel=.04)
    whole = Tempo(24000, speed)
    assert np.allclose(np.concatenate([whole.feed(sound), whole.finish()]), out), "however it is cut"


def test_normal_speed_changes_nothing():
    tempo = Tempo(24000, 1.0)
    assert tempo.feed(OURS) is OURS and len(tempo.finish()) == 0
