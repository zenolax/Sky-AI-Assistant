"""The dance. The little one drops out of the edge of the screen, gets hands and feet, and moves to the beat.

A move is a function: how many beats it has been going on, and how big it should be, to where everything is. Nothing remembers where
it was a moment ago, so it can't lose the beat: whatever has to land, lands when a beat number is whole. Lengths are in radii of the
ball, to the right and up, and the floor is at 0.
"""
from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, fields

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from ..contracts import Mood
from . import hats
from .ball import MARGIN, Ball, Look
from .theme import SKINS, color, ease, mix

RADIUS = 42.0               # of the ball, in pixels
LEG = .24                   # from the floor to the ball
FLOOR = 174.0               # from the edge of the screen to the floor, in pixels
WIDTH = 3.55                # how far to each side anything gets, in radii
PHRASE = 8                  # beats until the next move
CHANGE = .42                # seconds it takes to go over to it
BREATH, PATIENCE = .8, 5.5  # seconds of silence after which it stands still, and seconds it listens for a beat
KNOWN = .3                  # how sure of the beat it wants to be
ENTER, BOW, LEAVE = .46, .95, .34       # seconds it takes to come down, to bow, and to get out
LIGHTS = (Mood.IDLE, Mood.THINKING, Mood.LISTENING, Mood.ASKING, Mood.ACTING)       # whose colours it takes, one move after the other
Spot = tuple[float, float]


@dataclass
class Pose:
    x: float = 0.0          # how far the ball is from where it stands: to the right,
    y: float = 0.0          # and up
    squash: float = 0.0
    tilt: float = 0.0       # to the right
    turn: float = 0.0
    left: Spot = (-1.22, .02)           # hands, seen from the middle of the ball. Left is on our left
    right: Spot = (1.22, .02)
    foot_left: Spot = (-.40, 0.0)       # feet, seen from where it stands
    foot_right: Spot = (.40, 0.0)
    eyes: float = 1.05      # how open
    happy: float = 0.0
    look: Spot = (0.0, 0.0)
    swirl: float = 0.0


def blend(a: Pose, b: Pose, k: float) -> Pose:
    if k <= 0 or k >= 1:
        return a if k <= 0 else b
    way = lambda p, q: tuple(m + (n - m) * k for m, n in zip(p, q)) if isinstance(p, tuple) else p + (q - p) * k
    return Pose(*(way(getattr(a, f.name), getattr(b, f.name)) for f in fields(Pose)))


# --- ways to get from beat to beat --------------------------------------------------------------------

def arrive(b: float, quick: float = .5) -> float:
    """Waits, and then moves so that it gets there on the beat."""
    n = math.floor(b)
    return n + ease((b - n - 1 + quick) / quick)


def side(b: float, quick: float = .6) -> float:
    """-1 on even beats, 1 on odd ones."""
    return -math.cos(math.pi * arrive(b, quick))


def hop(b: float) -> float:
    """0 on every beat, 1 in between."""
    return abs(math.sin(math.pi * b))


def hit(b: float, sharp: float = 3) -> float:
    """1 on every beat, and soon over."""
    return max(math.cos(2 * math.pi * b), 0) ** sharp


def _to(a: Spot, b: Spot, k: float) -> Spot:
    return a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k


# --- the moves ----------------------------------------------------------------------------------------

def bounce(b: float, big: float) -> Pose:
    up, s = hop(b) ** .85, side(b)
    return Pose(.10 * s, .46 * big * up, .15 * hit(b) - .08 * up, .10 * s, 0, (-1.20, .22 + .62 * big * s), (1.20, .22 - .62 * big * s),
                (-.40 + .06 * s, .36 * big * up), (.40 + .06 * s, .36 * big * up), look=(.25 * s, -.1))


def two_step(b: float, big: float) -> Pose:
    """One foot goes ahead, the other one follows."""
    s, up, (n, part) = side(b, .75), hop(b), divmod(b, 1)
    way, k = 1 if n % 2 == 0 else -1, min(max((part - .25) / .75, 0), 1) * 1.35
    foot = lambda k, own: (.72 * big * way * (2 * ease(k) - 1) + own, .18 * math.sin(math.pi * ease(k)))
    return Pose(.72 * big * s, .10 * up, .10 * hit(b) - .03 * up, .17 * s, .22 * s, (-1.16 - .10 * s, .10 + .42 * s), (1.16 - .10 * s, .10 - .42 * s),
                foot(k if way < 0 else k - .35, -.38), foot(k if way > 0 else k - .35, .38), look=(.5 * s, 0))


def sway(b: float, big: float) -> Pose:
    s = -math.cos(math.pi * b)
    return Pose(.30 * s, .03 * hop(b), .05 * hit(b), .26 * s, 0, (-.62 + .46 * s, 1.30 - .10 * abs(s)), (.62 + .46 * s, 1.30 - .10 * abs(s)),
                (-.42, .12 * max(s, 0)), (.42, .12 * max(-s, 0)), eyes=1, happy=1)


def twist(b: float, big: float) -> Pose:
    s = side(b, .85)
    low = .10 + .10 * big * (.5 - .5 * math.cos(math.pi * b / 4))         # down, and up again
    return Pose(.05 * s, -low, .05 + low * .5, .05 * s, .62 * s, (-1.16 + .16 * abs(s), -.02 + .34 * s), (1.16 - .16 * abs(s), -.02 - .34 * s),
                (-.36 - .15 * s, 0), (.36 - .15 * s, 0), look=(-.2 * s, 0))


def clap(b: float, big: float) -> Pose:
    k = (1 + side(b, .55)) / 2                  # together on every other beat, where the snare drum is
    return Pose(0, .12 * big * hop(b), .11 * hit(b), .06 * math.sin(math.pi * b), 0, _to((-1.34, .20), (-.17, 1.45), k), _to((1.34, .20), (.17, 1.45), k),
                (-.42, .10 * hop(b)), (.42, .10 * hop(b)), eyes=1.1, happy=.0 + k, look=(0, -.5 * k))


def roof(b: float, big: float) -> Pose:
    k, s = .5 + .5 * math.cos(2 * math.pi * b), side(b / 2, .3)
    return Pose(.24 * s, .07 * k, .12 * (1 - k) - .05 * k, .09 * s, 0, (-.80, .92 + .50 * k * big), (.80, .92 + .50 * k * big),
                (-.44, .10 * (1 - k) * (s > 0)), (.44, .10 * (1 - k) * (s < 0)), look=(.1 * s, -.55))


def moonwalk(b: float, big: float) -> Pose:
    """Forwards on the spot, and backwards all the same."""
    x, way = 1.05 * math.sin(math.pi * b / 4), min(max(2.4 * math.cos(math.pi * b / 4), -1), 1)

    def foot(b: float) -> Spot:
        n, k = divmod(b, 2)
        slides = k < 1                          # flat on the floor from front to back; the other one stands on its toes meanwhile
        at = -.42 + .84 * ease(k) if slides else .42 - .84 * ease(k - 1)
        return x + way * at, 0.0 if slides else .15 * math.sin(math.pi * min(max((k - 1) * 1.25, 0), 1))
    swing = math.sin(math.pi * b)
    return Pose(x, -.03, 0, -.13 * way, -.62 * way, (-1.12, -.10 + .20 * swing), (1.12, -.10 - .20 * swing), foot(b), foot(b + 1), eyes=.82, look=(-.4 * way, .1))


def spin(b: float, big: float) -> Pose:
    if b < 4:
        k = ease(b)
        ready = Pose(0, -.10 * k, .15 * k, 0, -.55 * k, (-1.22 + .42 * k, .02 - .12 * k), (1.22 + .03 * k, .02 + .23 * k), look=(-.4 * k, 0))
        k = 1 - (1 - max(b - 1, 0) / 3) ** 2.2  # two times around, on tiptoe, and it stands on the beat
        out = ease((b - 3.2) / .8)
        turning = Pose(0, .16 * math.sin(math.pi * k), -.11 * math.sin(math.pi * k) + .23 * ease((b - 3.8) / .2), 0, -.55 * (1 - k) + 4 * math.pi * k,
                       _to((-.98, .18), (-1.32, .95), out), _to((.98, .18), (1.32, .95), out), (-.16 - .3 * out, 0), (.16 + .3 * out, 0), happy=out, swirl=1 - out)
        return blend(ready, turning, ease((b - 1) / .3))
    up, open_ = hop(b), ease(b - 7)
    return Pose(0, .10 * up, .16 * hit(b) * (b < 4.4) + .07 * hit(b), .07 * math.sin(math.pi * b), 0, _to((-1.32, .95 + .12 * up), (-1.22, .02), open_),
                _to((1.32, .95 + .12 * up), (1.22, .02), open_), (-.46 + .06 * open_, 0), (.46 - .06 * open_, 0), happy=1 - open_)


def lean(b: float, big: float) -> Pose:
    """Further than anybody should be able to."""
    way, k = (1 if b < 4 else -1), b % 4
    a = way * .74 * (ease(k / 1.5) if k < 3 else 1 - ease(k - 3))
    at = lambda x, y: (x * math.cos(a) + y * math.sin(a), y * math.cos(a) - x * math.sin(a))
    return Pose(math.sin(a) * (1 + LEG), math.cos(a) * (1 + LEG) - 1 - LEG + .13 * abs(math.sin(a)), .04 * hit(b), a, 0, at(-1.16, -.18), at(1.16, -.18), (-.36, 0), (.36, 0),
                eyes=.70, look=(.5 * way * min(abs(a) * 2, 1), 0))


_ROBOT = ((-.5, (-1.25, .55), (1.25, -.45)), (-.5, (-1.25, -.45), (1.25, -.45)), (.5, (-1.25, -.45), (1.25, .55)), (.5, (-1.25, .55), (1.25, .55)),
          (0, (-1.05, .95), (1.05, -.35)), (0, (-1.05, -.35), (1.05, .95)), (-.7, (-1.25, .1), (.9, .1)), (.7, (-.9, .1), (1.25, .1)))


def robot(b: float, big: float) -> Pose:
    n = math.floor(b)
    k = min((b - n) / .20, 1)
    shake = math.exp(-(b - n) * 9) * math.sin((b - n) * 55) * .035          # it stops dead, and trembles
    (t1, l1, r1), (t2, l2, r2) = _ROBOT[(n - 1) % 8], _ROBOT[n % 8]
    return Pose(shake, .05 * (n % 2), 0, .10 * (1 if n % 4 < 2 else -1) * k, t1 + (t2 - t1) * k, _to(l1, l2, k), _to(r1, r2, k), eyes=.55, look=(0, 0))


def point(b: float, big: float) -> Pose:
    """Saturday night: up there, down here."""
    def to(way: int) -> Pose:
        k = (1 + side(b, .5)) / 2
        hand, hip, s = _to((-.62, -.42), (1.18, 1.38), k), (-1.12, -.28), (2 * k - 1) * way
        one, other = (hand[0] * way, hand[1]), (hip[0] * way, hip[1])
        return Pose(.24 * s, .05 * hop(b), .07 * hit(b), .17 * s, .25 * s, other if way > 0 else one, one if way > 0 else other,
                    (-.44, .13 * ease(s * 1.4)), (.44, .13 * ease(-s * 1.4)), look=(.7 * s, -.45 * k + .2))
    way = 1 if b % 8 < 4 else -1
    return blend(to(way), to(-way), ease((b % 4 - 3.35) / .65))         # the other hand's turn


def star(b: float, big: float) -> Pose:
    """All the way up, and everything out."""
    k = b % 2 / 2
    up = math.sin(math.pi * k) ** .9
    land = max(1 - k * 9, 0) + max(k * 9 - 8, 0) * .8
    return Pose(0, (.62 + .40 * big) * up, .24 * land - .10 * up, 0, 0, _to((-1.18, -.25), (-1.22, 1.02), up), _to((1.18, -.25), (1.22, 1.02), up),
                (-.40 - .52 * up, (.50 + .34 * big) * up), (.40 + .52 * up, (.50 + .34 * big) * up), happy=min(up * 1.6, 1), look=(0, -.3 * up))


def listen(b: float, big: float) -> Pose:
    """A hand behind the ear and a foot that taps, until it has got the beat."""
    tap = hop(b)
    return Pose(.05, .05 * tap, .04 * hit(b), .15, .12, (-1.16, -.20 + .05 * tap), (1.02, .50 + .04 * tap), (-.40, 0), (.44, .13 * tap), eyes=1.1, look=(.55, -.45))


def wait(b: float, big: float) -> Pose:
    """The music has stopped. Now what?"""
    s = math.sin(math.pi * b / 4)
    return Pose(0, 0, .02, .05 * s, .25 * s, (-1.12, -.30), (1.12, -.30), eyes=1.15, look=(.6 * s, -.15))


def ripple(b: float, big: float) -> Pose:
    """A wave that goes in at one hand and out at the other."""
    at = lambda late: max(math.sin(math.pi * (b - late) / 2), 0) ** 2
    s = -math.cos(math.pi * b / 2)
    return Pose(.22 * s, .07 * at(.6), .05 * at(1.4), .15 * s, .18 * s, (-1.25, .02 + .85 * at(0)), (1.25, .02 + .85 * at(1.2)), eyes=.85, happy=.4, look=(.5 * s, -.2))


def snap(b: float, big: float) -> Pose:
    """Step, snap. Step, snap."""
    s, k = side(b / 2, .45), (1 + side(b, .4)) / 2
    return Pose(.42 * s, .05 * hop(b), .08 * hit(b), .14 * s, .18 * s, _to((-1.10, -.25), (-1.24, .72), k), _to((1.10, -.25), (1.24, .72), k),
                (.42 * s - .40, .10 * math.sin(math.pi * k)), (.42 * s + .40, .10 * math.sin(math.pi * k)), eyes=.8, look=(.4 * s, 0))


def run(b: float, big: float) -> Pose:
    """The running man: one knee up while the other foot slides back."""
    def foot(b: float, own: float) -> Spot:
        n, k = divmod(b, 2)
        return (own + .24 - .48 * ease(k), 0.0) if k < 1 else (own - .24 + .48 * ease(k - 1), .44 * math.sin(math.pi * (k - 1)))
    s = math.sin(math.pi * b)
    return Pose(0, .16 * hop(b), .11 * hit(b), .10, .30, (-1.10, .15 + .42 * s), (1.10, .15 - .42 * s), foot(b, -.26), foot(b + 1, .26), look=(.3, 0))


def pogo(b: float, big: float) -> Pose:
    up, s = hop(b) ** .8, side(b / 2, .5)
    return Pose(.16 * s, (.34 + .18 * big) * up, .17 * hit(b) - .08 * up, .10 * s, 0, (-1.02, .95 + .35 * up), (1.02, .95 + .35 * up),
                (.16 * s - .30, (.30 + .18 * big) * up), (.16 * s + .30, (.30 + .18 * big) * up), happy=1, look=(0, -.3))


def kicks(b: float, big: float) -> Pose:
    """A foot flies out on every beat, left and right in turn."""
    out = lambda b: max(math.sin(math.pi * (b + .5)), 0) ** 1.5
    left, right = out(b), out(b + 1)
    lean = left - right
    return Pose(.12 * lean, .10 * hop(b), .09 * hit(b), .14 * lean, 0, (-1.18, .10 + .50 * right), (1.18, .10 + .50 * left),
                (-.36 - .50 * left, .40 * left), (.36 + .50 * right, .40 * right), look=(-.4 * lean, .1))


def shuffle(b: float, big: float) -> Pose:
    """Feet out and in, and the hands roll around each other."""
    x, wide, a = .50 * math.sin(math.pi * b / 4), .5 + .5 * math.cos(2 * math.pi * b), math.pi * b
    roll = lambda a: (.42 * math.cos(a), -.30 + .24 * math.sin(a))
    return Pose(x, .11 * (1 - wide), .10 * hit(b), .09 * math.sin(math.pi * b), .2 * math.sin(math.pi * b / 4), roll(a + math.pi), roll(a),
                (x - .24 - .34 * wide, .09 * (1 - wide)), (x + .24 + .34 * wide, .09 * (1 - wide)), happy=.5, look=(0, .2))


SLOW = (sway, lean, ripple, snap, moonwalk)     # for less than 92 beats a minute,
FAST = (run, pogo, kicks, shuffle, star)        # and for more than 138
CALM = (sway, lean, two_step, moonwalk, twist, snap)
LIVELY = (two_step, clap, twist, point, roof, robot, moonwalk, bounce, spin)
WILD = (star, bounce, spin, clap, roof, star)
ASKED = {"moonwalk": moonwalk, "robot": robot, "spin": spin, "twist": twist, "lean": lean, "jump": star, "clap": clap}     # what one can ask for


# --- the dancer ---------------------------------------------------------------------------------------

class Dancer:
    """Comes when it is told to begin, and goes when it is told to finish. The music is anything with a pulse(now)."""

    def __init__(self, dice: random.Random | None = None) -> None:
        self._dice = dice or random.Random()
        self.music = None
        self.look = Look()
        self._t = 0.0                           # seconds since it came
        self._leaving: float | None = None      # seconds since it was told to go
        self._bows = True
        self._move: Callable[[float, float], Pose] = bounce
        self._from: Callable[[float], Pose] | None = None       # what it would do at a beat if it went on with the last move,
        self._changed = 0.0                     # and for how many seconds it hasn't
        self._began = 0.0                       # the beat on which this move began
        self._tempo = 1.0                       # beats of the dance to a beat of the music: half when that is too fast for anybody
        self._recent: list[Callable] = []
        self._heard = False                     # there has been music
        self._kind = 0                          # -1 for the slow moves, 1 for the fast ones
        self._asked = False                     # somebody wants to see just this one, so it goes on for longer
        self._light = 0
        self._top, self._deep = SKINS[Mood.IDLE].top, SKINS[Mood.IDLE].deep
        self._big, self._beat, self._bars = .7, 0.0, [0.0] * 9
        self._pose = Pose()
        self._height = 0.0                      # how far it is above the floor on its way in or out
        self._size = 1.0
        self.hat = ""
        self._limbs = 0.0                       # hands and feet come out when it has landed
        self._was = (0.0, 0.0)
        self._slosh, self._slosh_speed = 0.0, 0.0
        self._sparks: list[list[float]] = []
        self._hands_were: tuple[Spot, Spot] = ((0, 0), (0, 0))
        self._smear = [0.0, 0.0]
        self._balls: dict[int, Ball] = {}
        self._blink = 1.0

    @property
    def out(self) -> bool:
        """Whether there is anything of it to see."""
        return self.music is not None

    @property
    def leaving(self) -> bool:
        return self._leaving is not None

    def begin(self, music, first: str = "") -> None:
        """first is one of ASKED, or nothing in particular."""
        move = ASKED.get(first)
        self._asked = self._asked and self.out or bool(move)
        if not self.out:
            self._t, self._leaving, self._limbs, self._sparks = 0.0, None, 0.0, []
            self._height, self._size = FLOOR / RADIUS, .62
            pulse = music.pulse(time.perf_counter())
            self._move, self._from, self._recent, self._light = move or (bounce if pulse.sure > KNOWN else listen), None, [], 0
            self._top, self._deep = SKINS[Mood.IDLE].top, SKINS[Mood.IDLE].deep
            self._began, self._tempo, self._changed, self._heard = math.ceil(pulse.beat), 1.0, 0.0, False
        elif self._leaving is not None and self._leaving > BOW:
            return                              # too late, it has jumped
        elif move:
            self._change(move, math.floor(self._beat), .5 if music.pulse(time.perf_counter()).pace > 2.62 else 1.0)       # these are not made for that
        self.music, self._leaving = music, None

    def _change(self, move: Callable[[float, float], Pose], began: float, tempo: float) -> None:
        old, start, pace = self._move, self._began, self._tempo
        self._from, self._changed = lambda beat: old(max((beat - start) * pace, 0) % PHRASE, self._big), 0.0
        self._move, self._began, self._tempo = move, began, tempo

    def finish(self, bow: bool = True) -> None:
        """Take a bow and go, or just go."""
        if self.out and (self._leaving is None or not bow):
            self._leaving, self._bows = 0.0 if bow else max(self._leaving or 0.0, BOW), bow

    # --- movement ---

    def step(self, dt: float, now: float) -> None:
        if not self.out:
            return
        self._t += dt
        pulse = self.music.pulse(now)
        self._beat = pulse.beat
        self._big += ((.45 + .55 * pulse.drive if pulse.sure > .15 else .72) - self._big) * (1 - math.exp(-dt * 2))
        self._bars = list(pulse.bars)
        self._changed += dt
        self._choose(pulse)
        b = (pulse.beat - self._began) * self._tempo
        pose = self._move(max(b, 0) % PHRASE, self._big)
        if self._from and self._changed < CHANGE:       # the old move ends as the new one begins
            pose = blend(self._from(pulse.beat), pose, ease(self._changed / CHANGE))
        if self._t < ENTER + .5:                # it stands for a moment after it has come down
            pose = blend(Pose(squash=.20 * max(1 - abs(self._t - ENTER) / .16, 0), eyes=1.2), pose, ease((self._t - ENTER) / .5))
        self._height, self._size = 0.0, 1.0
        if self._t < ENTER:
            k = self._t / ENTER
            self._height, self._size = FLOOR / RADIUS * (1 - k * k), .62 + .38 * k
        if self._leaving is not None:
            pose = self._go(dt, pose)
        if not self.out:
            return
        self._limbs += ((1.0 if self._t > ENTER * .9 and not self._height > .9 else 0.0) - self._limbs) * (1 - math.exp(-dt * 16))
        self._feel(pose, dt)
        self._pose = pose
        self._glitter(dt, pose, b)

    def _go(self, dt: float, pose: Pose) -> Pose:
        """A bow, a leap, and it's gone."""
        self._leaving += dt
        t = self._leaving
        k = ease(t / .28) * (1 - ease((t - BOW + .22) / .22))
        pose = blend(pose, Pose(0, -.10 * k, .13 * k, 0, 0, (-1.30 + .02 * k, .42), (.50, -.34), eyes=1, happy=1, look=(0, 1.1 * k)), ease(t / .28) if self._bows else 0)
        if t > BOW:
            k = min((t - BOW) / LEAVE, 1)
            self._height, self._size = (FLOOR / RADIUS + .6) * k * k, 1 - .38 * k
            pose.squash = .16 * (1 - k * 4) if k < .25 else -.12
            if k >= 1:
                self.music = self._leaving = None
                self._bows = True
        return pose

    def _choose(self, pulse) -> None:
        """Another move every eight beats, wilder when the music is."""
        self._heard = self._heard or pulse.sure > KNOWN
        if self._heard and pulse.quiet > BREATH:
            if self._move is not wait:
                self._change(wait, math.floor(pulse.beat), 1.0)
            return
        if self._move is wait:                  # there it is again
            self._change(listen, math.floor(pulse.beat), 1.0)
        kind = -1 if pulse.pace * 60 < 92 - 4 * self._kind else 1 if pulse.pace * 60 > 138 - 4 * self._kind else 0
        if self._move is listen:                # to a song for as long as it takes, but not to nothing, and not forever
            if pulse.sure < KNOWN and self._changed < ENTER + (PATIENCE if pulse.drive else 1.3):
                return
        elif kind != self._kind and not self._asked and pulse.sure > KNOWN and self._changed > 1.5:
            pass                                # another tempo, other moves, and right now
        elif -2 * PHRASE < (pulse.beat - self._began) * self._tempo < PHRASE * (1 + self._asked):
            return
        drive = pulse.drive if pulse.sure > .15 else .55
        kinds = SLOW if kind < 0 else FAST if kind > 0 else CALM if drive < .45 else WILD if drive > .88 and self._dice.random() < .5 else LIVELY
        move = self._dice.choice([m for m in kinds if m not in self._recent[-3:]] or kinds)
        start = round(pulse.beat)
        start += (start + pulse.back) % 2       # odd beats of the dance are the ones with the snare drum
        self._change(move, start - (2 if start > pulse.beat + .6 else 0), 1.0)
        self._kind = kind
        self._recent, self._asked = [*self._recent[-3:], move], False
        self._light += 1

    def _feel(self, pose: Pose, dt: float) -> None:
        """What the ball looks like while it does that: its colour, its eyes, and the liquid that can't keep up."""
        k, t = self.look, self._t
        skin, soft = SKINS[LIGHTS[self._light % len(LIGHTS)]], 1 - math.exp(-dt * 3.2)
        self._top, self._deep = mix(self._top, skin.top, soft), mix(self._deep, skin.deep, soft)
        k.top, k.deep = self._top, self._deep
        speed = (pose.x - self._was[0]) / max(dt, .001), (pose.y + self._height - self._was[1]) / max(dt, .001)
        self._was = pose.x, pose.y + self._height
        pull = (min(max(speed[0], -9), 9) * .055 - self._slosh) * 90 - self._slosh_speed * 5.5           # a spring that is late
        self._slosh_speed += pull * min(dt, .03)
        self._slosh += self._slosh_speed * min(dt, .03)
        beat = hit(self._beat, 2) if self._move is not wait else 0.0
        k.level, k.wave, k.glow = .56 + .03 * beat, .30 + .55 * self._big, .75 + .55 * beat * self._big
        k.slope, k.swirl = min(max(self._slosh, -.6), .6), pose.swirl
        k.squash, k.tilt, k.turn = min(max(pose.squash, -.24), .26), pose.tilt, math.remainder(pose.turn, 2 * math.pi)
        k.look_x, k.look_y, k.happy = pose.look[0], pose.look[1], min(max(pose.happy, 0), 1)
        self._blink = 0.0 if t % 3.7 < .13 else 1.0
        k.left += (pose.eyes * self._blink - k.left) * .5
        k.right += (pose.eyes * self._blink - k.right) * .5
        for n, (at, was) in enumerate(zip((pose.left, pose.right), self._hands_were)):
            self._smear[n] += (min(math.dist(at, was) / max(dt, .001) * .030, .34) - self._smear[n]) * .4
        self._hands_were = pose.left, pose.right

    def _glitter(self, dt: float, pose: Pose, b: float) -> None:
        """Sparks from clapping hands, drops from a landing."""
        before = b - dt * 2.5
        crossed = math.floor(b) if math.floor(b) != math.floor(before) else None
        if crossed is not None and self._limbs > .9 and not self.leaving:
            if self._move is clap and crossed % 2 == 1:
                self._burst(pose.x, pose.y + 1 + LEG + 1.45, 9, (0, 2 * math.pi), 3.4)
            elif self._move is star and crossed % 2 == 0 or self._move is spin and crossed == 4:
                self._burst(pose.x, .1, 12, (.12 * math.pi, .88 * math.pi), 4.2)
        for s in self._sparks:
            s[0] += s[2] * dt
            s[1] += s[3] * dt
            s[3] -= 9.5 * dt
            s[5] += dt
        self._sparks = [s for s in self._sparks if s[5] < s[6]]

    def _burst(self, x: float, y: float, count: int, between: tuple[float, float], speed: float) -> None:
        for _ in range(count):
            a, v = self._dice.uniform(*between), self._dice.uniform(.4, 1) * speed
            self._sparks.append([x, y, math.cos(a) * v, math.sin(a) * v, self._dice.uniform(.035, .075), 0.0, self._dice.uniform(.25, .5)])

    # --- where it is, seen from the middle of the floor, in pixels ---

    def body(self) -> QRectF:
        x, y = self._pose.x * RADIUS, -(self._pose.y + 1 + LEG + self._height) * RADIUS
        r = RADIUS * self._size
        return QRectF(x - r, y - r, 2 * r, 2 * r)

    @staticmethod
    def reach() -> QRectF:
        return QRectF(-WIDTH * RADIUS, -FLOOR, 2 * WIDTH * RADIUS, FLOOR + 32)

    # --- drawing ---

    def paint(self, p: QPainter, scale: float, solid: float = 1.0) -> None:
        """Around the middle of the floor, which is where the painter's zero has to be."""
        if not self.out:
            return
        r, pose, there = RADIUS, self._pose, min(max(self._t / ENTER, 0), 1) * (1 - min(max(((self._leaving or 0) - BOW) / LEAVE, 0), 1))
        p.setPen(Qt.PenStyle.NoPen)
        self._paint_lights(p, there * solid)
        high = max(pose.y + self._height, 0)
        p.setOpacity(there * solid * max(.42 - .22 * high, .06))
        p.setBrush(QColor(4, 6, 12))
        wide = r * (.86 - .16 * min(high, 2))
        p.drawEllipse(QPointF(pose.x * r * .9, 2), wide, r * .15)
        p.setOpacity(solid)
        limbs = min(max(self._limbs, 0), 1)
        if limbs > .02:
            lift = self._height * r
            self._foot(p, pose.foot_left, -1, limbs, lift)
            self._foot(p, pose.foot_right, 1, limbs, lift)
        body = self.body()
        self._paint_ball(p, body, scale)
        if limbs > .02:
            for n, hand in enumerate((pose.left, pose.right)):
                self._hand(p, body.center(), hand, n, limbs)
        for x, y, _vx, _vy, size, age, life in self._sparks:
            fade = 1 - age / life
            p.setBrush(color(mix(self._top, (1, 1, 1), .55), min(fade * 1.7, 1)))
            p.drawEllipse(QPointF(x * r, -y * r), size * r * (.5 + .5 * fade), size * r * (.5 + .5 * fade))

    def _paint_lights(self, p: QPainter, seen: float) -> None:
        """The floor glows with the beat, and what the music does stands left and right of it."""
        r, beat = RADIUS, hit(self._beat, 1.5)
        p.save()
        p.scale(1, .17)
        glow = QRadialGradient(QPointF(self._pose.x * r * .5, 0), 2.7 * r)
        glow.setColorAt(0, color(self._top, .62 * seen * (.62 + .38 * beat)))
        glow.setColorAt(.45, color(mix(self._top, self._deep, .4), .24 * seen))
        glow.setColorAt(1, color(self._deep, 0))
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(self._pose.x * r * .5, 0), 2.7 * r, 2.7 * r)
        p.restore()
        other = SKINS[LIGHTS[(self._light + 1) % len(LIGHTS)]].top
        p.setOpacity(1)
        for n, level in enumerate(self._bars):
            high = (4 + 66 * level * (.80 + .20 * beat)) * seen
            tint = mix(self._top, other, n / 9)
            for way in (-1, 1):
                x = way * (1.42 + .205 * n) * r
                g = QLinearGradient(QPointF(x, 0), QPointF(x, -high))
                g.setColorAt(0, color(tint, .20 * seen))
                g.setColorAt(1, color(mix(tint, (1, 1, 1), .12), .88 * seen))
                p.setBrush(QBrush(g))
                p.drawRoundedRect(QRectF(x - 2.3, -high, 4.6, high), 2.3, 2.3)

    def _paint_ball(self, p: QPainter, body: QRectF, scale: float) -> None:
        px = max(16, round(body.width() * MARGIN * scale / 4) * 4)
        ball = self._balls.get(px)
        if ball is None:
            if len(self._balls) > 8:
                self._balls.clear()
            ball = self._balls[px] = Ball(px, over=1)
        data = ball.draw(self.look, self._t)
        image = QImage(data.data, px, px, px * 4, QImage.Format.Format_RGBA8888_Premultiplied)
        half = px / scale / 2
        # it rests on its feet, however flat it is
        p.drawImage(QRectF(body.center().x() - half, body.center().y() - half + self.look.squash * RADIUS * self._size, 2 * half, 2 * half), image)
        hats.draw(p, self.hat, body.center() + QPointF(0, self.look.squash * RADIUS * self._size), body.width() / 2, self.look.squash, self.look.tilt)

    def _hand(self, p: QPainter, middle: QPointF, at: Spot, n: int, seen: float) -> None:
        r = RADIUS * .215 * seen
        x, y = middle.x() + at[0] * RADIUS * self._size * seen, middle.y() - at[1] * RADIUS * self._size * seen
        p.save()
        p.translate(x, y)
        g = QRadialGradient(QPointF(-r * .30, -r * .38), r * 1.5)
        g.setColorAt(0, QColor(255, 255, 255))
        g.setColorAt(.55, color(mix(self._top, (1, 1, 1), .74)))
        g.setColorAt(1, color(mix(self._deep, self._top, .55)))
        p.setPen(QPen(QColor(10, 12, 20, 90), 1))
        p.setBrush(QBrush(g))
        inwards = 1 if n == 0 else -1
        thumb = QPainterPath()
        thumb.addEllipse(QPointF(inwards * r * .78, -r * .50), r * .40, r * .40)
        hand = QPainterPath()
        hand.addEllipse(QPointF(0, 0), r * (1 + .25 * self._smear[n]), r * (1 + .25 * self._smear[n]))
        p.drawPath(hand.united(thumb))
        p.restore()

    def _foot(self, p: QPainter, at: Spot, way: int, seen: float, lift: float) -> None:
        """A shoe, with its toes outwards, or where the dancer looks."""
        r, turned = RADIUS, math.sin(self._pose.turn) if math.cos(self._pose.turn) > -.2 else 0
        toes = way if abs(turned) < .45 else math.copysign(1, turned)
        w, h = r * .36 * seen, r * .27 * seen
        x, y = at[0] * r, -at[1] * r - lift
        p.save()
        p.translate(x, y + 2)
        p.rotate(-toes * min(at[1] * 60, 34) * -1)
        path = QPainterPath(QPointF(-w * .78 * toes, 0))
        path.cubicTo(-w * .95 * toes, -h * .8, -w * .40 * toes, -h * 1.25, -w * .05 * toes, -h * 1.02)
        path.cubicTo(w * .35 * toes, -h * .80, w * 1.12 * toes, -h * .78, w * 1.05 * toes, 0)
        path.closeSubpath()
        g = QLinearGradient(QPointF(0, -h * 1.2), QPointF(0, 0))
        g.setColorAt(0, color(mix(self._deep, self._top, .75)))
        g.setColorAt(.75, color(mix(self._deep, (0, 0, 0), .25)))
        g.setColorAt(.76, QColor(246, 249, 255))
        g.setColorAt(1, QColor(214, 222, 236))
        p.setPen(QPen(QColor(10, 12, 20, 100), 1))
        p.setBrush(QBrush(g))
        p.drawPath(path)
        p.restore()
