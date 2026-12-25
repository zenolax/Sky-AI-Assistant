"""Pictures of the screen: a full-size grab of one monitor, the JPEG the model gets, and the tiny fingerprint."""
from __future__ import annotations

import ctypes
import io
from collections.abc import Iterable

import numpy as np
from PIL import Image

from ..contracts import FINGERPRINT_SIZE, Rect
from .win32 import BITMAPINFOHEADER, gdi32, user32

DARK = 48               # the grey our own orb is painted over with, when it can't be hidden


class Blind(Exception):
    """Windows would not hand over a picture."""


def picture_size(width: int, height: int, side: int) -> tuple[int, int]:
    """The size of the picture the model gets: same shape, no side longer than `side`, never enlarged."""
    scale = min(1.0, side / max(width, height, 1))
    return max(round(width * scale), 1), max(round(height * scale), 1)


def paint_over(pixels: np.ndarray, area: Rect, hide: Iterable[Rect]) -> None:
    """Blot out these places. `area` is what the pixels show."""
    for rect in hide:
        r = area.overlap(rect)
        if r:
            pixels[r.top - area.top:r.bottom - area.top, r.left - area.left:r.right - area.left, :3] = DARK


def _image(pixels: np.ndarray) -> Image.Image:
    """A view, not a copy. The channels are blue, green, red, nothing: _rgb puts them right once it's small."""
    height, width = pixels.shape[:2]
    return Image.frombuffer("RGBX", (width, height), pixels, "raw", "RGBX", 0, 1)


def _rgb(image: Image.Image) -> Image.Image:
    blue, green, red, _ = image.split()
    return Image.merge("RGB", (red, green, blue))


def fingerprint(pixels: np.ndarray) -> bytes:
    """A tiny greyscale version. Every pixel counts, so a small change still shows, and only in the cell it is in."""
    image, (width, height) = _image(pixels), FINGERPRINT_SIZE
    if image.width % width or image.height % height:
        small = image.resize((width, height), Image.Resampling.BOX)
    else:
        small = image.reduce((image.width // width, image.height // height))        # the same, but quicker
    return _rgb(small).convert("L").tobytes()


def _cells(monitor: Rect, place: Rect, inside: bool) -> tuple[slice, slice]:
    """The part of a fingerprint that shows this place: the cells that are all in it, or all cells that touch it."""
    def along(start: int, end: int, origin: int, size: int, count: int) -> slice:
        first, last = (start - origin) * count, (end - origin) * count
        return slice(-(-first // size), last // size) if inside else slice(first // size, -(-last // size))

    wide, high = FINGERPRINT_SIZE
    return along(place.top, place.bottom, monitor.top, monitor.height, high), along(
        place.left, place.right, monitor.left, monitor.width, wide)


def only(tiny: bytes, monitor: Rect, places: Iterable[Rect]) -> bytes:
    """A fingerprint that is blank outside these places. A wallpaper may move all the time, and that is nobody's doing."""
    seen = np.frombuffer(tiny, np.uint8).reshape(FINGERPRINT_SIZE[::-1])
    kept = np.zeros_like(seen)
    for place in places:
        if r := monitor.overlap(Rect(place.left + 1, place.top + 1, place.right - 1, place.bottom - 1)):    # a cell may
            cells = _cells(monitor, r, inside=True)                             # end in the middle of a pixel
            kept[cells] = seen[cells]
    return kept.tobytes()


def without(tiny: bytes, monitor: Rect, place: Rect | None) -> bytes:
    """A fingerprint that is blank at this place."""
    r = place and monitor.overlap(place)
    if not r:
        return tiny
    kept = np.frombuffer(tiny, np.uint8).reshape(FINGERPRINT_SIZE[::-1]).copy()
    kept[_cells(monitor, r, inside=False)] = 0
    return kept.tobytes()


def jpeg(pixels: np.ndarray, side: int) -> bytes:
    image = _image(pixels)
    size = picture_size(image.width, image.height, side)
    factor = min(image.width // size[0], image.height // size[1])
    small = image.reduce(factor) if factor > 1 else image
    if small.size != size:
        small = small.resize(size, Image.Resampling.BICUBIC)
    out = io.BytesIO()
    _rgb(small).save(out, "JPEG", quality=80, subsampling=0)       # full colour, or small coloured text smears
    return out.getvalue()


class Camera:
    """Grabs monitors through GDI, reusing one bitmap. Use it from one thread at a time."""

    def __init__(self) -> None:
        self._size = (0, 0)
        self._dc = self._bitmap = None
        self._pixels: np.ndarray | None = None

    def grab(self, area: Rect, everything: bool = True) -> np.ndarray:
        """The pixels of this area, height x width x (blue, green, red, unused). Good until the next grab.

        `everything` makes sure see-through windows are in it, but makes the pointer blink once. Leave it off for
        quick checks in a row.
        """
        if area.width <= 0 or area.height <= 0:
            raise Blind("there is no monitor")
        screen = user32.GetDC(None)
        if not screen:
            raise Blind("no screen")
        try:
            if self._size != (area.width, area.height) or self._pixels is None:
                self._prepare(screen, area.width, area.height)
            how = 0x00CC0020 | (0x40000000 if everything else 0)    # copy; and layered windows too
            if not gdi32.BitBlt(self._dc, 0, 0, area.width, area.height, screen, area.left, area.top, how):
                raise Blind(f"BitBlt failed: {ctypes.get_last_error()}")
            gdi32.GdiFlush()
        finally:
            user32.ReleaseDC(None, screen)
        return self._pixels

    def _prepare(self, screen, width: int, height: int) -> None:
        self.close()
        header = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=width, biHeight=-height,
                                  biPlanes=1, biBitCount=32)        # a negative height means top row first
        bits = ctypes.c_void_p()
        self._dc = gdi32.CreateCompatibleDC(screen)
        self._bitmap = gdi32.CreateDIBSection(screen, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        if not self._dc or not self._bitmap or not bits.value:
            self.close()
            raise Blind("no memory for a picture")
        gdi32.SelectObject(self._dc, self._bitmap)
        memory = (ctypes.c_uint8 * (width * height * 4)).from_address(bits.value)
        self._pixels = np.frombuffer(memory, np.uint8).reshape(height, width, 4)
        self._size = width, height

    def close(self) -> None:
        self._pixels, self._size = None, (0, 0)
        if self._dc:
            gdi32.DeleteDC(self._dc)
        if self._bitmap:
            gdi32.DeleteObject(self._bitmap)
        self._dc = self._bitmap = None
