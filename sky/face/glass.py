"""What is behind the glass: the screen, small and blurred, as new as it gets.

Windows hands over every new picture of a monitor while it is still on the graphics card (Desktop Duplication). There it is
halved a few times, which costs nothing and blurs it, and only the last tiny one of about 120 by 68 dots comes over here. Because
that is all of the monitor, the glass can move and always shows what is right behind it. Where that doesn't work, a part of the
screen is read the old way, a few times a second.

Windows leaves us out of these pictures, unless screen shares are supposed to show us. Then nobody can know what is behind us, and
the glass takes its light from what is around it. With so much frost on it that looks the same.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from functools import lru_cache
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import QObject, QRectF, Signal
from PySide6.QtGui import QImage, QPainter, QScreen
from PySide6.QtWidgets import QWidget

from ..contracts import Rect
from .screens import _native, to_physical

log = logging.getLogger("sky.glass")
CELL = 16                   # so many dots of the screen become one, each way
FASTEST = 1 / 60            # seconds between two pictures at least
WAIT = 100                  # milliseconds to wait for the next picture, before looking whether anybody still wants it
LINGER = 4.0                # seconds without any glass after which it stops watching
CALM = 1 / 20               # seconds between two pictures while there is nothing new in them but ourselves
EDGE = 3                    # dots around our windows that have their shadow on them
LATE = .25                  # seconds that a picture can be older than the place of a window, at most


class _View(NamedTuple):
    image: QImage           # blurred
    area: Rect              # what part of the screens it shows, in physical pixels
    dots: np.ndarray        # the same as numbers: rows, columns, blue green red and nothing


class Backdrop(QObject):
    """One for everything that is made of glass. It watches on its own thread."""
    changed = Signal()      # there is something new to paint

    def __init__(self) -> None:
        super().__init__()
        self._spots: dict[object, tuple[Rect, Rect, bool]] = {} # who has glass where, on which monitor, and whether pictures show it
        self._been: list[tuple[float, Rect]] = []               # where they showed it until a moment ago
        self._views: dict[Rect, _View] = {}                     # by monitor
        self._told = False
        self.easy = False                                       # on a battery: fewer pictures
        self._wake = threading.Event()
        self._alive = True
        self._thread = threading.Thread(target=self._work, name="glass", daemon=True)
        self._thread.start()

    # --- for the glass ---

    def watch(self, who: object, spot: Rect | None = None, monitor: Rect | None = None, seen: bool = False) -> None:
        """There is glass at this spot now, or nowhere any more. Seen: pictures of the screen show it."""
        before, now = self._spots.get(who), (spot, monitor, seen)
        if before == now or spot is None and before is None:
            return
        if before and before[2]:
            self._been = [(when, where) for when, where in self._been if when > time.monotonic() - LATE] + [(time.monotonic(), before[0])]
        if spot is None:
            self._spots.pop(who, None)
        else:
            self._spots[who] = now
            self._wake.set()

    def paint(self, p: QPainter, widget: QWidget, part: QRectF, seen: bool = False) -> float | None:
        """Paint what is behind this part of a widget, and say how dark the glass on top of it has to be at least, 0 to 1, for
        white words to stand out. None when there is nothing to show. Seen: as in watch()."""
        self._told = False
        screen: QScreen = widget.screen()
        spot, monitor = to_physical(part.translated(widget.mapToGlobal(widget.rect().topLeft())), screen), _native(screen)
        self.watch(widget, spot, monitor, seen)
        view = self._views.get(monitor)
        if view is None:
            return None
        scale, at = screen.devicePixelRatio(), widget.mapToGlobal(widget.rect().topLeft())
        area = QRectF(monitor.left + (view.area.left - monitor.left) / scale, monitor.top + (view.area.top - monitor.top) / scale,
                      view.area.width / scale, view.area.height / scale)
        p.drawImage(area.translated(-at), view.image)
        dots = _under(view, spot)
        return needed(dots) if dots.size else None

    def close(self) -> None:
        self._alive = False
        self._wake.set()

    def _holes(self) -> list[Rect]:
        """Where the newest picture shows ourselves."""
        since = time.monotonic() - LATE
        return [spot for spot, _on, seen in list(self._spots.values()) if seen] + [where for when, where in self._been if when > since]

    # --- on its own thread ---

    def _work(self) -> None:
        eyes: dict[Rect, _Eye | _Grabber] = {}
        last, spent, seen, since, fresh = time.monotonic(), 0.0, 0, time.monotonic(), 0.0
        while self._alive:
            spots = list(self._spots.values())
            if not spots:
                if time.monotonic() - last > LINGER:
                    if eyes and seen:
                        log.info("the glass: %d pictures in %.0f s, %.1f ms each", seen, time.monotonic() - since, spent / seen * 1000)
                    for eye in eyes.values():
                        eye.close()
                    eyes.clear()
                    self._views.clear()
                    self._wake.wait()
                    last = since = time.monotonic()
                    spent, seen = 0.0, 0
                self._wake.clear()
                self._wake.wait(0.2)
                continue
            began = last = time.monotonic()
            monitors = {monitor for _spot, monitor, _shown in spots}
            for monitor in monitors:
                here = [spot for spot, on, _shown in spots if on == monitor]
                eye = eyes.get(monitor)
                if eye is None or eye.tired:
                    eye and eye.close()
                    eye = eyes[monitor] = _open(monitor, before=eye)
                try:
                    found = eye.look(here, WAIT if len(monitors) == 1 else 8)
                except OSError as trouble:              # the monitor was switched off, Windows shows the lock screen, a game took over
                    log.info("the glass lost sight: %s", trouble)
                    eye.close()
                    eyes[monitor] = _Grabber(monitor, 1.0)
                    continue
                if found is None:
                    continue
                looked = time.monotonic()
                ours = self._holes()
                dots = frost(without(*found, ours) if ours else found[0])
                old = self._views.get(monitor)
                view = _View(QImage(dots.tobytes(), dots.shape[1], dots.shape[0], dots.shape[1] * 4, QImage.Format.Format_RGB32).copy(), found[1], dots)
                self._views[monitor] = view
                spent, seen = spent + time.monotonic() - looked + eye.took, seen + 1
                if not self._told and (old is None or old.area != view.area or any(_differ(_under(old, spot), _under(view, spot)) for spot in here)):
                    self._told = True
                    self.changed.emit()
                    fresh = began
            alone = began - fresh > .5 and any(shown for _spot, _on, shown in spots)
            rest = (CALM if alone or self.easy else FASTEST) - (time.monotonic() - began)
            if rest > 0:
                time.sleep(rest)
        for eye in eyes.values():
            eye.close()


def without(bgra: np.ndarray, area: Rect, holes: list[Rect]) -> np.ndarray:
    """A small picture of the screen, but where these parts of it are goes on what is around them."""
    rows, columns = bgra.shape[:2]
    inside = np.zeros((rows + 2, columns + 2), bool)            # with one more all around, so that nothing is next to an edge
    for hole in holes:
        left, right = ((x - area.left) / max(area.width, 1) * columns for x in (hole.left, hole.right))
        top, bottom = ((y - area.top) / max(area.height, 1) * rows for y in (hole.top, hole.bottom))
        inside[max(int(top) - EDGE, 0) + 1:max(int(bottom) + EDGE + 1, 0) + 1, max(int(left) - EDGE, 0) + 1:max(int(right) + EDGE + 1, 0) + 1] = True
    inside[[0, -1]] = inside[:, [0, -1]] = False
    near = np.zeros_like(inside)
    for by in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        near |= np.roll(inside, by, (0, 1))
    inside, near = inside[1:-1, 1:-1], (near & ~inside)[1:-1, 1:-1]
    if not inside.any() or not near.any():
        return bgra
    out = bgra.copy()
    out[inside, :3] = _spread(inside.tobytes(), near.tobytes(), inside.shape) @ bgra[near][:, :3].astype(np.float32) + .5
    return out


@lru_cache(4)
def _spread(inside: bytes, near: bytes, shape: tuple[int, int]) -> np.ndarray:
    """How much every dot inside takes from every dot around it: the nearer, the more."""
    to, of = (np.argwhere(np.frombuffer(each, bool).reshape(shape)).astype(np.float32) for each in (inside, near))
    far = ((to[:, None] - of[None]) ** 2).sum(-1)
    share = 1 / (far * np.sqrt(far))
    return share / share.sum(1, keepdims=True)


def _under(view: _View, spot: Rect) -> np.ndarray:
    """The dots behind a spot, and one more around it."""
    (rows, columns), a = view.dots.shape[:2], view.area
    left, right = ((x - a.left) / max(a.width, 1) * columns for x in (spot.left, spot.right))
    top, bottom = ((y - a.top) / max(a.height, 1) * rows for y in (spot.top, spot.bottom))
    return view.dots[max(int(top) - 1, 0):max(int(bottom) + 2, 0), max(int(left) - 1, 0):max(int(right) + 2, 0)]


def _differ(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape != b.shape or bool(a.size) and int(np.abs(a.astype(np.int16) - b).max()) > 1


def needed(bgra: np.ndarray) -> float:
    """How much black, 0 to 1, it takes until the brighter parts of a picture are dark enough for white words."""
    light = float(np.percentile(bgra.reshape(-1, 4)[:, :3] @ np.array((.114, .587, .299), "float32"), 85)) / 255
    return min(max(1 - .40 / max(light, .01), .08), .6)


def frost(bgra: np.ndarray) -> np.ndarray:
    """Smear a small picture, and keep the colours lively."""
    a = bgra[..., :3].astype(np.float32)
    for axis in (0, 1):
        for _ in range(2):
            at = np.arange(a.shape[axis])
            a = (np.take(a, np.maximum(at - 1, 0), axis) + 2 * a + np.take(a, np.minimum(at + 1, len(at) - 1), axis)) / 4
    grey = a.mean(-1, keepdims=True)
    out = np.full((*a.shape[:2], 4), 255, np.uint8)
    out[..., :3] = np.clip(grey + (a - grey) * 1.5, 0, 255)
    return out


# --- ways to look ---

def _open(monitor: Rect, before: "_Eye | _Grabber | None") -> "_Eye | _Grabber":
    """The best way there is. If it fails, the old way for a while, and then another try."""
    if sys.platform != "win32":
        return _Grabber(monitor, 1e9)
    try:
        eye = _Eye(monitor)
        log.info("the glass sees %d x %d dots of %d x %d", eye.columns, eye.rows, monitor.width, monitor.height)
        return eye
    except (OSError, AttributeError) as trouble:
        patience = min(getattr(before, "patience", 1.0) * 2, 120.0)
        if patience < 5 or patience == 120.0:
            log.info("the glass has to look the slow way: %s", trouble)
        return _Grabber(monitor, patience)


class _Grabber:
    """Reads what is right behind the glass off the screen. That can hold up everybody who draws, so not too often."""

    def __init__(self, monitor: Rect, patience: float) -> None:
        self._monitor, self.patience = monitor, patience
        self._until = time.monotonic() + patience
        self._mss = None
        self._pause, self._next, self._last = .2, 0.0, b""
        self.took = 0.0

    @property
    def tired(self) -> bool:
        return time.monotonic() > self._until

    def look(self, spots: list[Rect], _patience: int) -> tuple[np.ndarray, Rect] | None:
        began = time.monotonic()
        if began < self._next:
            time.sleep(.03)
            return None
        m, room = self._monitor, (EDGE + 3) * CELL
        area = Rect(max(min(s.left for s in spots) - room, m.left), max(min(s.top for s in spots) - room, m.top),
                    min(max(s.right for s in spots) + room, m.right), min(max(s.bottom for s in spots) + room, m.bottom))
        if area.width < CELL or area.height < CELL:
            return None
        try:
            if self._mss is None:
                import mss
                self._mss = mss.MSS()
            shot = self._mss.grab({"left": area.left, "top": area.top, "width": area.width, "height": area.height})
        except Exception as trouble:            # locked, or no monitor any more
            self._next = began + 1
            log.debug("no picture: %s", trouble)
            return None
        picture = shrink(np.frombuffer(shot.raw, np.uint8).reshape(shot.height, shot.width, 4))
        now = picture.tobytes()
        self._pause = min(self._pause * 1.5, .8) if now == self._last else .2
        self._last, self.took = now, time.monotonic() - began
        self._next = began + self._pause
        return picture, area

    def close(self) -> None:
        self._mss and self._mss.close()
        self._mss = None


def shrink(bgra: np.ndarray) -> np.ndarray:
    h, w = bgra.shape[:2]
    rows, columns = h // CELL, w // CELL
    return bgra[:rows * CELL, :columns * CELL].reshape(rows, CELL, columns, CELL, 4).mean((1, 3), dtype=np.float32).astype(np.uint8)


class _Guid(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_uint8 * 8)]

    @classmethod
    def of(cls, text: str) -> "_Guid":
        a, b, c, d, e = text.split("-")
        return cls(int(a, 16), int(b, 16), int(c, 16), (ctypes.c_uint8 * 8)(*bytes.fromhex(d + e)))


class _Output(ctypes.Structure):        # DXGI_OUTPUT_DESC
    _fields_ = [("name", ctypes.c_wchar * 32), ("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long),
                ("attached", ctypes.c_int), ("rotation", ctypes.c_int), ("monitor", ctypes.c_void_p)]


class _News(ctypes.Structure):          # DXGI_OUTDUPL_FRAME_INFO
    _fields_ = [("presented", ctypes.c_int64), ("mouse", ctypes.c_int64), ("frames", ctypes.c_uint32), ("coalesced", ctypes.c_int), ("masked", ctypes.c_int),
                ("x", ctypes.c_long), ("y", ctypes.c_long), ("visible", ctypes.c_int), ("more", ctypes.c_uint32), ("shape", ctypes.c_uint32)]


class _Texture(ctypes.Structure):       # D3D11_TEXTURE2D_DESC
    _fields_ = [(name, ctypes.c_uint32) for name in ("width", "height", "levels", "count", "format", "samples", "quality", "usage", "bind", "access", "misc")]


class _Mapped(ctypes.Structure):        # D3D11_MAPPED_SUBRESOURCE
    _fields_ = [("data", ctypes.c_void_p), ("row", ctypes.c_uint32), ("depth", ctypes.c_uint32)]


_P, _U = ctypes.c_void_p, ctypes.c_uint32
_BGRA, _TIMEOUT = 87, 0x887A0027


def _call(this: ctypes.c_void_p, index: int, *arguments, types: tuple = (), nothing: bool = False) -> int:
    """Call a function of a COM object by its place in the table, the way C does it. Raises OSError when it says it failed."""
    table = ctypes.cast(this, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    answer = ctypes.WINFUNCTYPE(None if nothing else ctypes.c_long, _P, *types)(table[index])(this, *arguments)
    code = 0 if nothing else answer & 0xFFFFFFFF
    if code & 0x80000000 and code != _TIMEOUT:
        raise OSError(f"error {code:08X} from function {index}")
    return code


class _Eye:
    """Sees one monitor through Desktop Duplication. Every number in _call is the place of a function in Microsoft's dxgi1_2.h
    or d3d11.h."""

    tired, patience = False, 1.0

    def __init__(self, monitor: Rect) -> None:
        self._things: list[ctypes.c_void_p] = []        # to give back in the end
        self._monitor, self.took = monitor, 0.0
        self._holds, self._blind = False, True          # it hasn't seen anything yet
        try:
            self._begin(monitor)
        except BaseException:
            self.close()
            raise

    def _new(self) -> ctypes.c_void_p:
        return ctypes.c_void_p()

    def _own(self, thing: ctypes.c_void_p) -> ctypes.c_void_p:
        self._things.append(thing)
        return thing

    def _begin(self, monitor: Rect) -> None:
        dxgi, d3d11 = ctypes.WinDLL("dxgi"), ctypes.WinDLL("d3d11")
        factory = self._new()
        dxgi.CreateDXGIFactory1.argtypes = [ctypes.POINTER(_Guid), ctypes.POINTER(_P)]
        if dxgi.CreateDXGIFactory1(ctypes.byref(_Guid.of("770aae78-f26f-4dba-a829-253c83d1b387")), ctypes.byref(factory)):
            raise OSError("no DXGI")
        self._own(factory)
        adapter, output, width, height = self._find(factory, monitor)
        self._device, self._context = self._new(), self._new()
        d3d11.D3D11CreateDevice.argtypes = [_P, ctypes.c_int, _P, _U, _P, _U, _U, ctypes.POINTER(_P), _P, ctypes.POINTER(_P)]
        if code := d3d11.D3D11CreateDevice(adapter, 0, None, 0, None, 0, 7, ctypes.byref(self._device), None, ctypes.byref(self._context)):
            raise OSError(f"no Direct3D ({code & 0xFFFFFFFF:08X})")
        self._own(self._device), self._own(self._context)
        self._stream = self._new()
        _call(output, 22, self._device, ctypes.byref(self._stream), types=(_P, ctypes.POINTER(_P)))         # DuplicateOutput
        self._own(self._stream)
        self._make(width, height)

    def _find(self, factory: ctypes.c_void_p, monitor: Rect) -> tuple[ctypes.c_void_p, ctypes.c_void_p, int, int]:
        """The graphics card this monitor hangs on, the monitor itself, and its size."""
        for n in range(16):
            adapter = self._new()
            try:
                _call(factory, 12, n, ctypes.byref(adapter), types=(_U, ctypes.POINTER(_P)))                 # EnumAdapters1
            except OSError:
                break
            self._own(adapter)
            for m in range(16):
                plain, better, what = self._new(), self._new(), _Output()
                try:
                    _call(adapter, 7, m, ctypes.byref(plain), types=(_U, ctypes.POINTER(_P)))                # EnumOutputs
                except OSError:
                    break
                self._own(plain)
                _call(plain, 7, ctypes.byref(what), types=(ctypes.POINTER(_Output),))                       # GetDesc
                if (what.left, what.top) == (monitor.left, monitor.top):
                    if what.rotation > 1:
                        raise OSError("that monitor stands on its side")
                    _call(plain, 0, ctypes.byref(_Guid.of("00cddea8-939b-4b83-a340-a685226666cc")), ctypes.byref(better),
                          types=(ctypes.POINTER(_Guid), ctypes.POINTER(_P)))                                # as IDXGIOutput1
                    return adapter, self._own(better), what.right - what.left, what.bottom - what.top
        raise OSError("no graphics card knows this monitor")

    def _make(self, width: int, height: int) -> None:
        """Room for the picture and its smaller copies, and for the one that is small enough."""
        self._level = max(CELL.bit_length() - 1, 1)
        self.columns, self.rows = max(width >> self._level, 1), max(height >> self._level, 1)
        self._whole, self._view, self._small = self._new(), self._new(), self._new()
        texture = (ctypes.POINTER(_Texture), _P, ctypes.POINTER(_P))
        _call(self._device, 5, ctypes.byref(_Texture(width, height, self._level + 1, 1, _BGRA, 1, 0, 0, 0x28, 0, 1)), None, ctypes.byref(self._whole),
              types=texture)                                                                                # drawn to and read from, and it makes its own copies
        self._own(self._whole)
        _call(self._device, 7, self._whole, None, ctypes.byref(self._view), types=(_P, _P, ctypes.POINTER(_P)))        # CreateShaderResourceView
        self._own(self._view)
        _call(self._device, 5, ctypes.byref(_Texture(self.columns, self.rows, 1, 1, _BGRA, 1, 0, 3, 0, 0x20000, 0)), None, ctypes.byref(self._small),
              types=texture)                                                                                # the one we can read
        self._own(self._small)

    def look(self, _spots: list[Rect], patience: int) -> tuple[np.ndarray, Rect] | None:
        """The next picture, or None if there was none in so many milliseconds."""
        news, picture = _News(), self._new()
        self._let_go()
        if _call(self._stream, 8, patience, ctypes.byref(news), ctypes.byref(picture), types=(_U, ctypes.POINTER(_News), ctypes.POINTER(_P))) == _TIMEOUT:
            return None
        self._holds, began = True, time.monotonic()
        try:
            if not news.presented and not self._blind:
                return None                             # only the mouse has moved
            texture = self._new()
            _call(picture, 0, ctypes.byref(_Guid.of("6f15aaf2-d208-4e89-9ab4-489535d34f9c")), ctypes.byref(texture),
                  types=(ctypes.POINTER(_Guid), ctypes.POINTER(_P)))                                        # as ID3D11Texture2D
            try:
                self._copy(texture)
            finally:
                _call(texture, 2)
        finally:
            _call(picture, 2) if picture else None
            self._let_go()
        dots = self._read()
        if self._blind and not dots[..., :3].any():
            return None                                 # the very first one may be empty
        self._blind, self.took = False, time.monotonic() - began
        return dots, self._monitor

    def _copy(self, texture: ctypes.c_void_p) -> None:
        copy = (_P, _U, _U, _U, _U, _P, _U, _P)
        _call(self._context, 46, self._whole, 0, 0, 0, 0, texture, 0, None, types=copy, nothing=True)       # CopySubresourceRegion
        _call(self._context, 54, self._view, types=(_P,), nothing=True)                                     # GenerateMips
        _call(self._context, 46, self._small, 0, 0, 0, 0, self._whole, self._level, None, types=copy, nothing=True)

    def _read(self) -> np.ndarray:
        mapped = _Mapped()
        _call(self._context, 14, self._small, 0, 1, 0, ctypes.byref(mapped), types=(_P, _U, _U, _U, ctypes.POINTER(_Mapped)))      # Map
        try:
            rows = np.ctypeslib.as_array(ctypes.cast(mapped.data, ctypes.POINTER(ctypes.c_uint8)), (self.rows, mapped.row))
            return rows[:, :self.columns * 4].reshape(self.rows, self.columns, 4).copy()
        finally:
            _call(self._context, 15, self._small, 0, types=(_P, _U), nothing=True)                          # Unmap

    def _let_go(self) -> None:
        if self._holds:
            self._holds = False
            _call(self._stream, 14)                                                                         # ReleaseFrame

    def close(self) -> None:
        try:
            self._let_go()
        except OSError:
            pass
        while self._things:
            _call(self._things.pop(), 2)                                                                    # Release
