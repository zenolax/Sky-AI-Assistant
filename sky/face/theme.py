"""Colours, fonts and movement. One place, so everything the user sees belongs together."""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase

from ..contracts import Mood

RGB = tuple[float, float, float]

INK = QColor(10, 12, 19)
PLAIN = .8              # how dark see-through glass is at least when it can't be frosted: what is behind it is sharp then
FOAM = QColor(240, 247, 255)


@dataclass(frozen=True)
class Skin:
    top: RGB        # the liquid at its surface; also the accent colour of buttons and light
    deep: RGB       # the liquid at the bottom


# The colours of every mood follow from one that the user picks. Hues are angles in OKLCH, where the same step looks the same
# everywhere: 25 is red, 60 orange, 105 yellow, 150 green, 205 the blue of a clear sky, 265 the darkest blue, 330 pink.
YELLOW, NIGHT, GREEN, RED, SKY = 105.0, 268.0, 155.0, 22.0, 205.0
PRESETS = (("Sky", 205, 100), ("Mint", 165, 100), ("Meadow", 135, 100), ("Honey", 85, 100), ("Sunset", 55, 100), ("Coral", 25, 100),
           ("Rose", 355, 100), ("Orchid", 320, 100), ("Violet", 293, 100), ("Graphite", 250, 12))


def oklch(light: float, chroma: float, hue: float) -> RGB:
    """A colour as people see it. What a screen can't show gets less colourful, not another colour."""
    a, b = math.cos(math.radians(hue)), math.sin(math.radians(hue))
    for _ in range(40):
        x, y = chroma * a, chroma * b
        l, m, s = ((light + .3963377774 * x + .2158037573 * y) ** 3, (light - .1055613458 * x - .0638541728 * y) ** 3,
                   (light - .0894841775 * x - 1.2914855480 * y) ** 3)
        rgb = (4.0767416621 * l - 3.3077115913 * m + .2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - .3413193965 * s,
               -.0041960863 * l - .7034186147 * m + 1.7076147010 * s)
        if all(-.002 <= c <= 1.002 for c in rgb):
            break
        chroma *= .94
    return tuple(12.92 * c if c <= .0031308 else 1.055 * c ** (1 / 2.4) - .055 for c in (min(max(c, 0.0), 1.0) for c in rgb))


def mix(a: RGB, b: RGB, k: float) -> RGB:
    return tuple(x + (y - x) * k for x, y in zip(a, b))


def _apart(a: float, b: float) -> float:
    """How far b is from a, the short way round: -180 to 180."""
    return (b - a + 180) % 360 - 180


def _towards(hue: float, goal: float, by: float) -> float:
    way = _apart(hue, goal)
    return (hue + math.copysign(min(by, abs(way)), way)) % 360


def _skin(hue: float, vivid: float, lift: float = 0.0) -> Skin:
    """Bright at the surface; deeper down it gets darker, blues towards the night and yellows towards a sunset."""
    light = .80 + .07 * math.cos(math.radians(hue - 130)) + lift        # as bright as this hue gets without turning pale
    deep = hue - 30 if 62 < hue % 360 < 122 else _towards(hue, NIGHT, 20)
    top, deep = oklch(light, .185 * vivid, _towards(hue, YELLOW, 8)), oklch(light - .30, .245 * vivid, deep)
    near = max(0.0, 1 - abs(_apart(hue, SKY)) / 30) * vivid             # the one that everybody sees first is picked by eye
    return Skin(mix(top, (.30, .93, 1.00), near), mix(deep, (.05, .22, 1.00), near))


def moods(hue: float, vivid: float = 100) -> dict[Mood, Skin]:
    """What each mood looks like with this colour. Listening is lighter: a blue one turns green for that, an orange one yellow.
    Thinking goes the other way, asking takes the colour across, and what went right or wrong stays green or red."""
    k, hue = min(max(vivid / 100, 0.0), 1.0), hue % 360
    clear, strong = k > .3, max(k, .9)
    listening = hue + 45 if 72 <= hue <= 150 else _towards(hue, YELLOW, 48)
    thinking = hue + math.copysign(85, _apart(hue, NIGHT))
    asking = (hue + 180) % 360
    if min(abs(_apart(asking, GREEN)), abs(_apart(asking, RED))) < 36 or 88 < asking < 150 or not clear:
        asking = 78.0 if abs(_apart(hue, 78)) > 40 or not clear else 240.0
    error = RED if min(abs(_apart(hue, RED)), abs(_apart(asking, RED))) > 26 or not clear else 350.0
    return {Mood.IDLE: _skin(hue, k), Mood.LOADING: _skin(hue, k), Mood.LISTENING: _skin(listening, max(k, .5), .03), Mood.THINKING: _skin(thinking, max(k, .5)),
            Mood.ACTING: _skin(_towards(hue, YELLOW, 16), max(k, .25), .02), Mood.ASKING: _skin(asking, strong), Mood.PAUSED: _skin(hue, .16 * strong, -.04),
            Mood.DONE: _skin(GREEN, strong, .02), Mood.ERROR: _skin(error, strong, -.05)}


SKINS = moods(205)


def dress(hue: float, vivid: float = 100) -> None:
    """Change the colours of everything. Whoever draws looks them up in SKINS each time."""
    SKINS.update(moods(hue, vivid))


def accent() -> Skin:
    return SKINS[Mood.IDLE]


def color(rgb: RGB, alpha: float = 1.0) -> QColor:
    return QColor.fromRgbF(*(min(max(c, 0.0), 1.0) for c in rgb), min(max(alpha, 0.0), 1.0))


def css(rgb: RGB, alpha: float = 1.0) -> str:
    """The same for style sheets."""
    return "rgba({},{},{},{})".format(*(round(min(max(c, 0.0), 1.0) * 255) for c in rgb), round(alpha * 255))


_loaded = False


def font(px: float, bold: bool = False) -> QFont:
    """Figtree, shipped with the program; Windows fills in other scripts and emoji."""
    global _loaded
    if not _loaded:
        for file in (Path(__file__).parent / "fonts").glob("*.ttf"):
            QFontDatabase.addApplicationFont(str(file))
        _loaded = True
    f = QFont(["Figtree", "Segoe UI Variable Text", "Segoe UI"])
    f.setPixelSize(max(1, round(px)))
    f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Medium)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


class Spring:
    """A value that swings to its target. bounce 0 glides in, 0.5 clearly overshoots."""

    def __init__(self, value: float, speed: float = 14.0, bounce: float = 0.15) -> None:
        self.value = self.target = value
        self.velocity = 0.0
        self.speed, self.bounce = speed, bounce

    def set(self, value: float) -> None:
        """Jump there without moving."""
        self.value, self.target, self.velocity = value, value, 0.0

    def step(self, dt: float) -> float:
        damping = 2 * self.speed * (1 - self.bounce)
        for _ in range(n := max(1, math.ceil(dt / 0.008))):
            h = dt / n
            self.velocity += (self.speed ** 2 * (self.target - self.value) - damping * self.velocity) * h
            self.value += self.velocity * h
        if abs(self.target - self.value) < 1e-4 and abs(self.velocity) < 1e-3:
            self.value, self.velocity = self.target, 0.0
        return self.value

    @property
    def still(self) -> bool:
        return self.value == self.target and self.velocity == 0.0


def ease(k: float) -> float:
    k = min(max(k, 0.0), 1.0)
    return k * k * (3 - 2 * k)
