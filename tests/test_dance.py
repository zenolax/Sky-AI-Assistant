"""It dances, and to the beat: made-up songs whose beats are known exactly, moves that land where they have to, and a stage that is
clean again when it has left."""
import math
import os
import random
import threading
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from sky.voice import music
from sky.voice.music import OWN, Beat, Music, Pulse

RATE = 48000


# --- the beat -----------------------------------------------------------------------------------------

def drum(low, seconds, dice):
    t = np.arange(int(RATE * seconds)) / RATE
    if low:
        return np.sin(2 * np.pi * (48 * t + 3.4 * (1 - np.exp(-30 * t)))) * np.exp(-t * 14)
    return dice.standard_normal(len(t)) * np.exp(-t * 4 / seconds) * .5


def song(bpm, seconds, seed=1, start=.37):
    """Kick, snare, hats between the beats and a bass. And when its beats are; the snare is on every other one."""
    dice, out, gap = np.random.default_rng(seed), np.zeros(int(RATE * (seconds + 1)), "float32"), 60 / bpm
    beats = np.arange(start, seconds, gap)

    def put(sound, at, loud):
        i = int(RATE * at)
        out[i:i + len(sound)] += (sound * loud).astype("float32")[:len(out) - i]
    for n, at in enumerate(beats):
        put(drum(True, .28, dice), at, 1.0)
        if n % 2:
            put(drum(False, .18, dice), at, .8)
        put(drum(False, .05, dice), at + gap / 2, .4)
        t = np.arange(int(RATE * gap * .45)) / RATE
        for half in (0, gap / 2):
            put(sum(np.sin(2 * np.pi * 55 * k * t) / k for k in range(1, 6)) * np.exp(-t * 2), at + half, .3)
    return out[:int(RATE * seconds)] * .3, beats


def play(beat, sound, since=0.0, block=480):
    """Feed it as Windows would, and note when it counts a beat, and whether that one has the snare drum."""
    counted, last = [], None
    for i in range(0, len(sound) - block, block):
        at = since + (i + block) / RATE
        beat.feed(sound[i:i + block], at)
        p = beat.pulse(at)
        assert last is None or p.beat >= last, "a dancer can't go back"
        if last is not None and int(p.beat) > int(last):
            counted.append((at - (p.beat % 1) / p.pace, (int(p.beat) + p.back) % 2))
        last = p.beat
    return counted


@pytest.mark.parametrize("bpm", (92, 104, 124, 152))
def test_it_finds_the_beat(bpm):
    (sound, beats), beat = song(bpm, 13), Beat(RATE)
    counted = [(at, snare) for at, snare in play(beat, sound) if at > 7]
    nearest = [int(np.argmin(abs(beats - at))) for at, _ in counted]
    off = np.array([at - beats[n] for (at, _), n in zip(counted, nearest)])
    assert len(set(nearest)) == len(counted) >= 5 * bpm / 60 - 1 and abs(off).max() < .045, off
    assert abs(np.median(off)) < .02 and all(snare == n % 2 for (_, snare), n in zip(counted, nearest))
    pulse = beat.pulse(13.0)
    assert pulse.sure > .5 and pulse.drive > .8 and abs(pulse.pace * 60 / bpm - 1) < .01 and max(pulse.bars) > .4


def test_another_song_another_beat():
    one, _ = song(118, 9)
    two, beats = song(92, 13, seed=2)
    beat = Beat(RATE)
    play(beat, one)
    counted = [at for at, _ in play(beat, two, since=len(one) / RATE) if at > 9 + 9]
    assert len(counted) >= 5 and max(np.min(abs(beats + 9 - at)) for at in counted) < .05


def test_silence_is_noticed_and_the_clock_goes_on():
    beat = Beat(RATE)
    beat.start(0.0)
    assert beat.pulse(6.0).beat == pytest.approx(6 * OWN / 60) and beat.heard == -math.inf
    sound, _ = song(120, 8)
    play(beat, sound)
    before = beat.pulse(8.0)
    beat.quiet(8.2)                             # Windows hands out nothing at all when nothing is played
    for n in range(40):
        beat.quiet(8.2 + n * .15)
    after = beat.pulse(14.05)
    assert 8.0 - beat.heard < .5 and after.sure < .1 and max(after.bars) < .05
    assert after.beat - before.beat == pytest.approx(6.05 * 2, abs=.6), "it doesn't stop in the middle of a move"


class Speakers:
    """Plays a song as if Windows handed it out."""
    rate, channels, trouble, changed, opened = RATE, 2, None, False, 0
    sound = np.zeros(0, "float32")

    def __enter__(self):
        if Speakers.trouble:
            raise OSError(Speakers.trouble)
        Speakers.opened += 1
        self.begun, self.given = time.perf_counter(), 0
        return self

    def __exit__(self, *_): pass
    def others(self): return Speakers.changed

    def take(self):
        due, found = int((time.perf_counter() - self.begun) * RATE), []
        while self.given + 480 <= min(due, len(self.sound)):
            self.given += 480
            found.append((self.sound[self.given - 480:self.given], self.begun + self.given / RATE))
        return found


def wait(what, seconds=5.0):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it never happened"
        time.sleep(.01)


def test_listening_to_the_speakers(monkeypatch):
    monkeypatch.setattr(music, "_Speakers", Speakers)
    monkeypatch.setattr(Speakers, "sound", song(124, 5)[0])
    listener = Music()
    wait(lambda: listener.pulse(time.perf_counter()).sure > .3, 8)
    assert listener.quiet < .5 and abs(listener.pulse(time.perf_counter()).pace * 60 - 124) < 4
    was = Speakers.opened
    monkeypatch.setattr(Speakers, "changed", True)      # he puts his headphones on
    wait(lambda: Speakers.opened > was)
    listener.close()
    listener._thread.join(2)
    assert not listener._thread.is_alive()


def test_dancing_without_any_speakers(monkeypatch, caplog):
    monkeypatch.setattr(music, "_Speakers", Speakers)
    monkeypatch.setattr(Speakers, "trouble", "no speakers")
    with caplog.at_level("INFO", "sky.music"):
        listener = Music()
        time.sleep(.2)
        now = time.perf_counter()
        assert math.isinf(listener.quiet) and listener.pulse(now + 1).beat - listener.pulse(now).beat == pytest.approx(OWN / 60)
        listener.close()
        listener._thread.join(2)
    assert caplog.text.count("no speakers") == 1 and "Traceback" not in caplog.text


# --- the dancer ---------------------------------------------------------------------------------------

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QImage, QMouseEvent, QPainter, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from sky.contracts import Mood
from sky.face import dance
from sky.face.dance import ASKED, BOW, CALM, ENTER, LEAVE, LIVELY, WILD, Dancer
from sky.face.pill import CANVAS_H, CANVAS_W, Card, Pill

MOVES = list(dict.fromkeys((*CALM, *LIVELY, *WILD, *dance.SLOW, *dance.FAST, dance.listen, dance.wait)))


class Song:
    """Any music: a beat that a test can set."""
    beat, sure, drive, back, pace, quiet = 0.0, .9, .8, 0, 2.0, 0.0

    def __init__(self, **what):
        self.__dict__.update(what)

    def pulse(self, _now):
        return Pulse(self.beat, self.sure, self.drive, self.back, (.9,) * 9, self.pace, self.quiet)


@pytest.fixture(scope="module")
def qt():
    app = QApplication.instance() or QApplication([])
    for left_over in app.topLevelWidgets():
        left_over.hide()
    yield app


def picture(size, draw):
    image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    p = QPainter(image)
    draw(p)
    p.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).copy()


def go(dancer, music, seconds, fps=60):
    for _ in range(round(seconds * fps)):
        music.beat += music.pace / fps
        dancer.step(1 / fps, 0.0)


@pytest.mark.parametrize("move", MOVES, ids=lambda m: m.__name__)
def test_every_move_stays_on_the_stage_and_never_jerks(qt, move):
    dancer, music = Dancer(random.Random(3)), Song(drive=1.0)
    dancer.begin(music)
    dancer._t, dancer._limbs, reach = 9.0, 1.0, dancer.reach().toAlignedRect()
    size = reach.adjusted(-40, 0, 40, 40).size()
    for n in range(8 * 12):
        dancer._move, dancer._began, dancer._from = move, 0.0, None
        music.beat = n / 12
        dancer.step(1 / 24, 0.0)
        if n % 4 == 0:
            seen = picture(size, lambda p: (p.translate(-reach.left() + 40, -reach.top()), dancer.paint(p, 1.0)))[..., 3] > 8
            seen[:reach.height(), 40:40 + reach.width()] = False
            assert not seen.any(), f"beat {n / 12:.2f}: {seen.sum()} pixels outside"
    path = np.array([parts(move(b / 100 % 8, 1.0)) for b in range(801)])
    steps = np.diff(path, axis=0)
    steps[:, 4] = (steps[:, 4] + math.pi) % (2 * math.pi) - math.pi         # all the way around is where it was
    assert abs(steps).max() < .17, np.argwhere(abs(steps) > .17)[:9]
    assert path[:, 1].min() > -.4 and path[:, [10, 12]].min() > -1e-6, "nothing goes through the floor"


def parts(pose):
    return [number for part in vars(pose).values() for number in (part if isinstance(part, tuple) else (part,))]


def test_it_lands_on_the_beat():
    heights = np.array([dance.bounce(b / 100, 1.0).y for b in range(401)])
    assert heights[::100].max() < .02 and heights[50::100].min() > .4
    claps = np.array([math.dist(p.left, p.right) for p in (dance.clap(b / 100, 1.0) for b in range(401))])
    assert claps[100::200].max() < .4 and claps[0::200].min() > 2, "with the snare drum, on every other beat"


def test_the_moves_go_with_the_music(qt):
    def moves(**what):
        dancer, music, seen = Dancer(random.Random(4)), Song(**what), []
        dancer.begin(music)
        for _ in range(12 * 8):
            go(dancer, music, 1 / music.pace, 30)
            seen.append(dancer._move)
        starts = (music.beat - dancer._began) * dancer._tempo
        assert 0 <= starts <= 9 and (dancer._began + music.back) % 2 == 0, "the odd beats of a move are the ones with the snare drum"
        return set(seen[8:]), dancer
    calm, _ = moves(drive=.2)
    assert dance.listen not in calm
    wild, _ = moves(drive=1.0, back=1)
    assert calm <= {*CALM, dance.bounce} and len(calm) >= 4 and dance.star in wild and len(wild) >= 5
    quick, dancer = moves(pace=2.9)
    assert quick == set(dance.FAST) and dancer._tempo == 1.0, "every beat counts"
    slow, _ = moves(pace=1.2)
    assert slow == set(dance.SLOW)


def test_another_tempo_changes_the_moves_at_once(qt):
    dancer, music = Dancer(random.Random(4)), Song(pace=1.3)
    dancer.begin(music)
    go(dancer, music, 4)
    assert dancer._move in dance.SLOW
    music.pace = 2.8
    go(dancer, music, .3)
    assert dancer._move in dance.FAST


def test_it_stops_when_the_music_does(qt):
    dancer, music = Dancer(random.Random(4)), Song()
    dancer.begin(music)
    go(dancer, music, 3)
    music.quiet = 1.0
    go(dancer, music, 1)
    assert dancer._move is dance.wait
    music.quiet = 0.0
    go(dancer, music, .1)
    assert dancer._move is not dance.wait
    dancer.begin(Song(quiet=math.inf, sure=0.0, drive=0.0))
    dancer = Dancer(random.Random(4))
    dancer.begin(music := Song(quiet=math.inf, sure=0.0, drive=0.0))
    go(dancer, music, 4)
    assert dancer._move not in (dance.wait, dance.listen), "without any music it makes up its own"


@pytest.mark.parametrize("bpm", (68, 172))
def test_slow_and_quick_songs_are_not_mixed_up(bpm):
    sound, _ = song(bpm, 13)
    beat = Beat(RATE)
    play(beat, sound)
    assert abs(beat.pulse(13.0).pace * 60 / bpm - 1) < .02


def test_it_never_jerks_between_the_moves(qt):
    """Also when it changes its mind about which beats have the snare drum, or when the tempo changes."""
    dice = random.Random(12)
    dancer, music, last, worst = Dancer(dice), Song(), None, 0
    dancer.begin(music)
    for n in range(120 * 120):
        if n % 200 == 0:
            music.back, music.drive, music.pace, music.sure = dice.choice((0, 1)), dice.random(), dice.uniform(1.2, 3.1), dice.random()
        if n % 1500 == 700:
            dancer.begin(music, dice.choice(sorted(ASKED)))
        music.beat += music.pace / 120
        dancer.step(1 / 120, 0.0)
        now = np.array([dancer._pose.x, dancer._pose.y + dancer._height, *dancer._pose.foot_left, *dancer._pose.foot_right])
        if last is not None and n > 120:
            worst = max(worst, abs(now - last).max())
        last = now
    assert worst < .16, worst


def test_it_listens_first(qt):
    dancer, music = Dancer(random.Random(5)), Song(sure=0.0)
    dancer.begin(music)
    go(dancer, music, 3)
    assert dancer._move is dance.listen
    music.sure = .5                             # there it is
    go(dancer, music, .1)
    assert dancer._move is not dance.listen and dancer._light == 1
    dancer.finish(bow=False)
    go(dancer, music, .5)
    dancer.begin(music)
    assert dancer._move is dance.bounce, "it knows this song"
    for music, patience in ((Song(sure=0.0, drive=0.0), 1.8), (Song(sure=0.0), 6.2)):
        dancer = Dancer(random.Random(5))
        dancer.begin(music)
        go(dancer, music, patience - .3)
        assert dancer._move is dance.listen
        go(dancer, music, .5)
        assert dancer._move is not dance.listen, "then without"
    dancer = Dancer(random.Random(6))
    dancer.begin(music, "robot")
    seen = []
    for _ in range(18):
        go(dancer, music, .5)
        seen.append(dancer._move is dance.robot)
    assert seen[:14] == [True] * 14 and not seen[-1]


def test_it_comes_and_goes(qt):
    dancer, music = Dancer(random.Random(1)), Song()
    dancer.finish()
    assert not dancer.out
    dancer.begin(music, "robot")
    assert dancer.out and not dancer.leaving
    above = dancer.body().center().y()
    go(dancer, music, .1)
    assert dancer.body().center().y() < -100 or above == 0
    go(dancer, music, ENTER + .6)
    assert dancer._move is dance.robot and -90 < dancer.body().center().y() < -40
    dancer.begin(music, "moonwalk")
    assert dancer._move is dance.moonwalk
    dancer.finish()
    go(dancer, music, BOW * .6)
    assert dancer.leaving and dancer.look.happy == 1
    dancer.begin(music)                         # once more!
    assert not dancer.leaving
    dancer.finish()
    go(dancer, music, BOW + LEAVE + .1)
    assert not dancer.out and not dancer.leaving
    dancer.begin(music)
    go(dancer, music, 1)
    dancer.finish(bow=False)
    go(dancer, music, LEAVE + .05)
    assert not dancer.out
    assert set(ASKED.values()) <= set(MOVES)


def stage(rest_as="waves", where=.5):
    pill = Pill()
    pill._run = lambda: None
    pill.wear(rest_as, True, 0, 0, 0)
    pill.place(QRect(0, 0, 1280, 720), where)
    pill.show()
    return pill


def pictures(pill, music, seconds):
    for _ in range(round(seconds * 60)):
        music.beat += music.pace / 60
        pill.advance(1 / 60)


@pytest.mark.parametrize("rest_as, where", [("waves", .5), ("cloud", 1.0), ("nothing", 0.0)])
def test_the_bar_goes_on_stage_whenever_there_is_nothing_to_say(qt, rest_as, where):
    pill, music = stage(rest_as, where), Song()
    pictures(pill, music, .5)
    pill.dance(music)
    pictures(pill, music, 1.5)
    assert pill._dancer.out and pill._home.value < .02, "there is only one of it"
    middle = pill._stage()
    assert 0 <= middle.x() + pill._dancer.reach().left() and middle.x() + pill._dancer.reach().right() <= CANVAS_W and middle.y() < CANVAS_H
    pill.show_card(Card(Mood.DONE, "Playing it."))
    pictures(pill, music, .6)
    assert not pill._dancer.out and pill._glass.value > .9, "words come first"
    pill.show_card(Card())
    pictures(pill, music, 1.2)
    assert pill._dancer.out and not pill._dancer.leaving
    pill.dance(None)
    pictures(pill, music, 1.6)
    assert not pill._dancer.out
    pictures(pill, music, .8)
    assert pill._home.value > .98
    pill.dance(music)
    pictures(pill, music, 1)
    pill.hide()                                 # a game begins
    assert not pill._dancer.out
    pill.show()
    pictures(pill, music, .5)
    assert pill._dancer.out
    pill.close()


def test_nothing_of_it_is_left_behind(qt):
    """As in test_face: the screen looks like a full repaint would, however little was painted."""
    pill, music, dice = stage(), Song(drive=1.0), random.Random(8)
    for n in range(26):
        if n % 9 == 0:
            pill.dance(music)
        elif n % 9 == 7:
            pill.dance(None)
        elif n % 9 == 4:
            pill.show_card(Card(Mood.DONE, "Hello there"))
        elif n % 9 == 5:
            pill.show_card(Card())
        for _ in range(dice.choice((3, 9, 20, 50, 100))):
            music.beat += 1 / 30
            pill.advance(1 / 60)
            qt.processEvents()
        seen = qt.primaryScreen().grabWindow(pill.winId()).toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        a = np.frombuffer(seen.constBits(), np.uint8).reshape(seen.height(), seen.width(), 4).astype(int)
        b = picture(seen.size(), lambda p: pill.render(p, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)).astype(int)
        off = (abs(a - b) > 24).any(2)
        ys, xs = np.where(off)
        assert off.sum() < 12, f"step {n}: {off.sum()} pixels left over around {xs.mean():.0f},{ys.mean():.0f}"
    pill.close()


def test_a_click_on_the_dancer(qt, monkeypatch):
    from sky.face import pill as module
    through, at, told = [], [QPoint()], []
    monkeypatch.setattr(module.winlook, "click_through", lambda _w, on: through.append(on))
    monkeypatch.setattr(module.QCursor, "pos", lambda: at[0])
    pill, music = stage(), Song()
    pill.poked.connect(lambda: told.append("poked"))
    pill.opened.connect(lambda: told.append("opened"))
    pill.dance(music)
    pictures(pill, music, 2)
    middle = pill._dancer.body().center() + pill._stage()
    for spot, falls in ((middle, False), (pill._stage() + QPointF(110, -20), True), (middle, False)):      # the ball, the lights, the ball
        at[0] = pill.mapToGlobal(spot.toPoint())
        pill._feel()
        assert through[-1] is falls, spot
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        button = Qt.MouseButton.LeftButton
        event = QMouseEvent(kind, middle, pill.mapToGlobal(middle), button, button, Qt.KeyboardModifier.NoModifier)
        (pill.mousePressEvent if kind == QEvent.Type.MouseButtonPress else pill.mouseReleaseEvent)(event)
    assert told == ["poked"]
    pill.close()


def test_a_dancer_is_quick_to_draw(qt):
    dancer, music = Dancer(random.Random(2)), Song()
    dancer.begin(music)
    go(dancer, music, 1)
    begun = time.perf_counter()
    for _ in range(40):
        go(dancer, music, 1 / 60)
        picture(dancer.reach().toAlignedRect().size(), lambda p: (p.translate(160, 180), dancer.paint(p, 1.0)))
    assert (time.perf_counter() - begun) / 40 < .03
