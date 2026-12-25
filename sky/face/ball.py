"""The ball: a glass sphere half full of glowing liquid, with eyes.

A small software shader. It runs on the CPU on purpose: the graphics card is often busy running the
model or a game, and at this size numpy draws a frame in about a millisecond.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .theme import RGB

F = np.float32
MARGIN = 1.9        # the picture is this much wider than the sphere, to leave room for the glow


@dataclass
class Look:
    """Everything about the ball that can move."""
    top: RGB = (.30, .93, 1.00)
    deep: RGB = (.05, .22, 1.00)
    level: float = .42      # how full, 0 to 1
    wave: float = .25       # how rough the surface is
    swirl: float = 0.0      # 1 is a whirlpool
    glow: float = .8
    look_x: float = 0.0     # where the eyes point, -1 to 1
    look_y: float = 0.0
    left: float = 1.0       # how open each eye is: 0 shut, 1 open, 1.2 wide
    right: float = 1.0
    happy: float = 0.0      # 1 is ^ ^
    dizzy: float = 0.0      # 1 is x x
    squash: float = 0.0     # flattened above 0, stretched below
    tilt: float = 0.0       # the face leans, in radians
    turn: float = 0.0       # how far it has turned around, in radians: at half a turn there is no face to be seen
    slope: float = 0.0      # the liquid leans, because the ball has just been moved


def _smooth(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


class Ball:
    """Draws the ball into a square of `size` pixels: premultiplied RGBA, 8 bits."""

    def __init__(self, size: int, over: int = 0) -> None:
        """over: how many dots across to work out for each one that is shown. 0 is as many as it takes to look good standing still."""
        self.size = size
        self.diameter = size / MARGIN
        self._over = over or (3 if self.diameter < 24 else 2 if self.diameter < 160 else 1)
        inner = min(size, 2 * math.ceil(self.diameter * 1.17 / 2) + 2 + size % 2)
        self._offset = (size - inner) // 2
        n = inner * self._over
        reach = inner / self.diameter
        axis = ((np.arange(n, dtype=F) + .5) / n * 2 - 1) * reach
        self._u, self._v = np.meshgrid(axis, axis)
        self._px = 2 * reach / n
        self._inner = inner
        axis = ((np.arange(size, dtype=F) + .5) / size * 2 - 1) * MARGIN
        u, v = np.meshgrid(axis, axis)
        r = np.sqrt(u * u + v * v)
        self._glow = (np.exp(-np.maximum(r - 1, 0) * 4.6) * (.30 + .20 * v / np.maximum(r, .01)) * _smooth(1.86, 1.25, r)).astype(F)
        self._eyes = 1 + .30 * min(max((80 - self.diameter) / 40, 0), 1)     # bigger eyes on a small ball

    def draw(self, look: Look, t: float) -> np.ndarray:
        top, deep = np.array(look.top, F), np.array(look.deep, F)
        rgb, cover = self._sphere(look, t, top, deep)
        if self._over > 1:
            n, o = self._inner, self._over
            rgb = rgb.reshape(n, o, n, o, 3).mean((1, 3))
            cover = cover.reshape(n, o, n, o).mean((1, 3))
        alpha = self._glow * F(look.glow)
        out = np.empty((self.size, self.size, 4), F)
        out[..., :3] = alpha[..., None] * (top * .60 + deep * .45)
        out[..., 3] = alpha
        a, b = self._offset, self._offset + self._inner
        patch, c = out[a:b, a:b], cover[..., None]
        patch[..., :3] = patch[..., :3] * (1 - c) + rgb * c
        patch[..., 3:] = patch[..., 3:] * (1 - c) + c
        np.minimum(out[..., :3], out[..., 3:], out=out[..., :3])
        return (np.clip(out, 0, 1) * 255 + .5).astype(np.uint8)

    def _sphere(self, k: Look, t: float, top: np.ndarray, deep: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        px = self._px
        u, v = self._u / (1 + k.squash * .8), self._v / (1 - k.squash)
        r2 = u * u + v * v
        r = np.sqrt(r2)
        cover = _smooth(1 + px, 1 - px, r)
        z = np.sqrt(1 - np.minimum(r2, .9999))

        # Dark glass, lighter towards the rim
        rim = (1 - z) ** 2.4
        shade = 1.55 + .45 * (-v * .6 - u * .25 + z * .5)
        edge_light = rim * (.55 - .45 * v)
        glass = shade[..., None] * np.array((.022, .028, .050), F) + edge_light[..., None] * (.10 + .34 * top)

        # The liquid's surface: a front edge, and a back edge seen from slightly above
        x = u * (1 + .22 * z)
        surface = 1 - 2 * k.level
        amp = .035 + .17 * k.wave
        lean = k.slope * u
        front = surface + lean + amp * (np.sin(x * 3.1 + t * 2.6) * .55 + np.sin(x * 5.3 - t * 3.7 + 1.3) * .30
                                 + np.sin(x * 9.1 + t * 6.1) * .15 * k.wave)
        back = (surface + lean - .11 * math.sqrt(max(0, 1 - surface * surface)) * np.sqrt(1 - np.minimum(x * x, 1))
                + amp * .8 * (np.sin(x * 2.7 - t * 2.1 + 2) * .6 + np.sin(x * 4.9 + t * 3.1) * .4))
        wet = _smooth(-px * 1.5, px * 1.5, v - front)
        lid = _smooth(-px * 1.5, px * 1.5, v - back) * (1 - wet)
        depth = np.clip((v - front) / (1.02 - surface), 0, 1)

        # Light moving inside it
        turn = k.swirl * (2.2 * (1 - r) + t * 2.4)
        cos, sin = np.cos(turn), np.sin(turn)
        qx, qy = u * cos - v * sin, u * sin + v * cos
        veins = (np.sin(qx * 3.4 + 1.5 * np.sin(qy * 2.6 + t * 1.3) + t * .9)
                 + np.sin(qy * 4.1 + 1.7 * np.sin(qx * 2.2 - t * 1.1) - t * 1.2))
        veins = np.clip(1 - np.abs(veins) * .62, 0, 1) ** 3
        light = (.50 + .62 * np.exp(-(u * u * 1.6 + (v - .35) ** 2 * 2.2)) + .70 * veins * (.35 + .65 * z)) * (.30 + .70 * z ** .55)
        foam = np.exp(-((v - front) / (.030 + px)) ** 2) * wet * .95
        body = (1 - depth) ** 1.25
        liquid = (deep + (top - deep) * body[..., None]) * light[..., None] + foam[..., None] * (.55 * top + .45)
        col = glass * (1 - wet)[..., None] + liquid * wet[..., None]
        lid *= .72
        col = col * (1 - lid)[..., None] + ((.45 + .55 * z) * lid)[..., None] * (top * .50 + .10)
        thrown = (1 - wet) * (1 - lid) * .20 * np.exp(-np.maximum(0, front - v) * 3.2) * z     # light on the glass above
        col += thrown[..., None] * top

        self._draw_eyes(col, k, u, v, top)

        # Reflections: a soft window top left, a thin rim, a glint bottom right
        hx, hy = u + .36, v + .56
        shine = np.exp(-((hx * .86 + hy * .5) ** 2 * 11 + (-hx * .5 + hy * .86) ** 2 * 60)) * .57
        line = _smooth(.90, .985, r) * _smooth(1.01, .985, r)
        line *= .18 + .62 * np.clip(-v * .8 - u * .45, 0, 1) + .55 * np.clip(v * .75 + u * .5, 0, 1)
        glint = np.exp(-((u - .50) ** 2 + (v - .60) ** 2) * 70) * .35
        col += shine[..., None] + line[..., None] * (.35 + .65 * top) + glint[..., None] * (.4 + .6 * top)

        col = np.maximum(col, 0) * 1.22
        return np.where(col < .7, col, .7 + .3 * (1 - np.exp(-(col - .7) / .3))), cover    # bright spots roll off softly

    def _draw_eyes(self, col: np.ndarray, k: Look, u: np.ndarray, v: np.ndarray, top: np.ndarray) -> None:
        cos, sin, big = math.cos(k.tilt), math.sin(k.tilt), self._eyes
        eu, ev = u * cos + v * sin, v * cos - u * sin
        px = self._px
        dist = None
        for side, open_ in ((-1, k.left), (1, k.right)):
            cx, cy = side * .30 + k.look_x * .30, -.16 + k.look_y * .24
            if k.turn:
                around = math.asin(min(max(cx, -.95), .95)) + k.turn
                if math.cos(around) < .12:
                    continue                    # it is on the other side
                cx = math.sin(around)
            shut = 1 - min(max(open_, 0), 1)
            round_off = .55 + .45 * math.sqrt(max(.15, 1 - min(cx * cx + cy * cy, .85)))   # narrower near the edge
            half_w, half_h = (.104 + .050 * shut) * round_off * big, (.040 + .180 * max(open_, 0)) * big
            radius = min(half_w, half_h)
            dx, dy = eu - cx, ev - cy - .06 * shut
            d = np.sqrt(np.maximum(np.abs(dx) - (half_w - radius), 0) ** 2 + np.maximum(np.abs(dy) - (half_h - radius), 0) ** 2) - radius
            if k.happy > .01:
                arc = np.abs(np.sqrt(dx * dx + (dy - .09) ** 2) - .150 * big) - .056 * big
                d = d + (np.maximum(arc, dy - .070) - d) * k.happy
            if k.dizzy > .01:
                p, q = np.abs(dx + dy) * .7071, np.abs(dx - dy) * .7071
                cross = np.minimum(np.maximum(p - .040 * big, q - .15 * big), np.maximum(q - .040 * big, p - .15 * big))
                d = d + (cross - d) * k.dizzy
            dist = d if dist is None else np.minimum(dist, d)
        if dist is None:
            return
        eye = _smooth(px * 1.2, -px * 1.2, dist)[..., None]
        halo = np.exp(-np.maximum(dist, 0) * 11)[..., None] * .40
        col *= 1 - .45 * np.exp(-np.maximum(dist, 0) * 16)[..., None]        # a dark seat, so eyes stand out from bright liquid
        col *= 1 - eye
        col += eye * (.90 + .10 * top) * 1.6 + halo * (top * .8 + .1) * (1 - eye)
