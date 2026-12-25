"""Draws the pictures in the README again: uv run docs/pictures.py. Needs ffmpeg.

The bar, the ball and the settings are the real ones, drawn by the same code as on a PC, only without a screen. The desktop behind
them is made up.
"""
import math
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SKY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(HERE.parent))

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, Signal  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

qt = QApplication([])
from sky import memory, reminders, replies, routines  # noqa: E402
from sky.config import Settings  # noqa: E402
from sky.contracts import Mood  # noqa: E402
from sky.face import theme  # noqa: E402
from sky.face.pill import CANVAS_W, Card, Pill  # noqa: E402
from sky.face.settings import SettingsWindow  # noqa: E402
from sky.voice.music import Pulse  # noqa: E402

FPS = 25
W, H, SCALE = 640, 276, 1.6         # of the made-up desktop


def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def mix(a: str, b: str, t: float) -> QColor:
    a, b = QColor(a), QColor(b)
    return QColor.fromRgbF(*(p + (q - p) * t for p, q in zip(a.getRgbF()[:3], b.getRgbF()[:3])))


def hills(p: QPainter, dark: float) -> None:
    """The wallpaper, by day and by night."""
    air = QLinearGradient(0, 0, 0, H)
    air.setColorAt(0, mix("#7cc3ee", "#0f1a36", dark))
    air.setColorAt(1, mix("#e3f3fb", "#33416e", dark))
    p.fillRect(QRectF(0, 0, W, H), air)
    p.setPen(Qt.PenStyle.NoPen)
    for x, y, color, seen in ((118, 112 + 40 * dark, "#fff3c4", 1 - dark), (353, 104, "#e8ecff", dark)):
        color = QColor(color)
        color.setAlphaF(seen)
        p.setBrush(color)
        p.drawEllipse(QPointF(x, y), 19, 19)
    stars = random.Random(5)
    for _ in range(46):
        x, y, size = stars.uniform(0, W), stars.uniform(4, 150), stars.uniform(.4, 1.1)
        p.setBrush(QColor(255, 255, 255, int(190 * dark)))
        p.drawEllipse(QPointF(x, y), size, size)
    for height, wave, shift, day, night in ((78, 26, .4, "#8fd0b4", "#27406a"), (52, 20, 2.1, "#5fb58f", "#1d3157"), (28, 15, 4.0, "#3d9a78", "#142443")):
        land = QPainterPath(QPointF(0, H))
        for x in range(0, W + 9, 8):
            land.lineTo(x, H - height - wave * math.sin(x / 105 + shift) - wave * .3 * math.sin(x / 41 + shift))
        land.lineTo(W, H)
        p.setBrush(mix(day, night, dark))
        p.drawPath(land)


def window(p: QPainter, box: QRectF, dark: float, kind: str) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    for spread in (7, 4, 2):
        p.setBrush(QColor(10, 25, 50, 14))
        p.drawRoundedRect(box.adjusted(-spread, -spread + 3, spread, spread + 3), 9 + spread, 9 + spread)
    p.setBrush(mix("#ffffff", "#20242f", dark))
    p.drawRoundedRect(box, 9, 9)
    bar = QPainterPath()
    bar.addRoundedRect(QRectF(box.x(), box.y(), box.width(), 30), 9, 9)
    bar.addRect(QRectF(box.x(), box.y() + 12, box.width(), 10))
    p.save()
    p.setClipRect(QRectF(box.x(), box.y(), box.width(), 22))
    p.setBrush(mix("#eef2f7", "#2a2f3c", dark))
    p.drawPath(bar)
    p.restore()
    p.setBrush(mix("#b9c4d1", "#59627a", dark))
    p.drawRoundedRect(QRectF(box.x() + 11, box.y() + 8, 44, 6), 3, 3)
    for n in range(3):
        p.drawEllipse(QPointF(box.right() - 14 - 13 * n, box.y() + 11), 2.6, 2.6)
    inside = box.adjusted(15, 36, -15, -12)
    if kind == "notes":
        for n, length in enumerate((.46, .92, .84, .95, .6, .88, .9, .4)):
            y = inside.y() + n * 14 + (4 if n else 0)
            if y + 6 > inside.bottom():
                break
            p.setBrush(mix("#53657c", "#dfe6f5", dark) if not n else mix("#d3dbe5", "#454d61", dark))
            p.drawRoundedRect(QRectF(inside.x(), y, inside.width() * length, 7 if not n else 5), 3, 3)
    else:
        across, colors = 3, ("#f2a65a", "#6fc3df", "#8bd17c", "#e57f84", "#b79ced", "#f3d250")
        size = (inside.width() - 8 * (across - 1)) / across
        for n, color in enumerate(colors):
            tile = QRectF(inside.x() + n % across * (size + 8), inside.y() + n // across * (size * .72 + 8), size, size * .72)
            if tile.bottom() < box.bottom() - 6:
                p.setBrush(mix(color, QColor(color).darker(135).name(), dark))
                p.drawRoundedRect(tile, 5, 5)


def subtitle(p: QPainter, text: str, seen: float) -> None:
    """What somebody says to it."""
    p.setOpacity(seen)
    p.setFont(theme.font(13))
    wide = p.fontMetrics().horizontalAdvance(text) + 28
    box = QRectF((W - wide) / 2, H - 34, wide, 25)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(8, 12, 22, 205))
    p.drawRoundedRect(box, 12.5, 12.5)
    p.setPen(QColor("#ffffff"))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    p.setOpacity(1)


def bar(rest_as: str = "cloud", hue: int = 205) -> Pill:
    theme.dress(hue, 100)
    random.seed(4)
    pill = Pill()
    pill.wear(rest_as, True, 0.0, 0.0, 0.0)
    pill.place(QRect(0, 0, 1920, 1080), .5)
    pill.show()
    pill._timer.stop()
    return pill


def film(name: str, size: tuple[int, int], seconds: float, frame) -> None:
    """frame(t) draws the picture at t seconds. The colours are chosen once for the whole film."""
    w, h = size
    out = HERE / name
    look = "split[a][b];[a]palettegen=max_colors=224:stats_mode=full[c];[b][c]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
    ffmpeg = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-",
                               "-vf", look, "-loop", "0", str(out)], stdin=subprocess.PIPE)
    for n in range(int(seconds * FPS)):
        picture = frame(n / FPS).convertToFormat(QImage.Format.Format_RGB888)
        data, line = bytes(picture.constBits()), picture.bytesPerLine()
        ffmpeg.stdin.write(b"".join(data[y * line:y * line + 3 * w] for y in range(h)))
    ffmpeg.stdin.close()
    ffmpeg.wait()
    print(f"{name}: {out.stat().st_size / 1e6:.1f} MB")


def paint(pill: Pill, width: float, height: float, scale: float, behind) -> QImage:
    picture = QImage(round(width * scale), round(height * scale), QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(picture)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    behind(p)
    p.translate(-(pill._anchor - width / 2), 0)
    pill.render(p, QPoint(0, 0))
    p.end()
    return picture


def at_work() -> None:
    """Two wishes, from the first word to the answer."""
    pill, now, dark, left = bar(), [0.0], [None], [None]
    first, second = "Dark mode, and put Notes on the left", "Set a pizza timer for 12 minutes"
    timer = reminders.carry_out(reminders.understand(second))

    def loud(t: float) -> float:
        return max(0.0, .5 + .35 * math.sin(t * 17) + .3 * math.sin(t * 7.3)) * .8

    def listen(): pill.show_card(Card(Mood.LISTENING, field="Listening…", mic=True, close=True))
    def look(x, y): pill.look_at(960 + x - W / 2, y)
    script = [
        (1.0, listen), (3.1, lambda: pill.show_card(Card(Mood.THINKING, first, esc=True))),
        (4.0, lambda: (pill.show_card(Card(Mood.ACTING, "Switching to dark mode", "Step 1", esc=True)), dark.__setitem__(0, now[0]))),
        (5.0, lambda: (pill.show_card(Card(Mood.ACTING, "Moving “Notes”", "Step 2", esc=True)), left.__setitem__(0, now[0] + .15), look(430, 160))),
        (5.7, lambda: look(120, 160)), (6.3, lambda: (pill.look_at(None), pill.show_card(Card(Mood.DONE, "Dark mode is on, and Notes is on the left.", "1 step, 4 seconds, 1.2k tokens", close=True)))),
        (8.7, lambda: pill.show_card(Card())), (9.7, listen), (11.4, lambda: pill.show_card(Card(Mood.DONE, timer, close=True))), (13.4, lambda: pill.show_card(Card())),
        (13.5, lambda: pill.count_down("11:58")), (14.5, lambda: pill.count_down("11:57")), (15.5, lambda: pill.count_down("11:56"))]
    talking = ((1.35, 2.9, f"“Sky, {first[0].lower()}{first[1:]}.”"), (10.0, 11.2, f"“{second}.”"))
    begun: list[QImage] = []

    def frame(t: float) -> QImage:
        now[0] = t
        while script and script[0][0] <= t:
            script.pop(0)[1]()
        pill.set_level(loud(t) if any(a < t < b for a, b, _text in talking) else 0.0)
        for _ in range(3):
            pill.advance(1 / FPS / 3)
        pill._timer.stop()
        night = ease((t - dark[0]) / .5) if dark[0] is not None else 0.0
        moved = ease((t - left[0]) / .45) if left[0] is not None else 0.0

        def behind(p: QPainter) -> None:
            hills(p, night)
            window(p, QRectF(392, 98, 210, 132), night, "photos")
            window(p, QRectF(312 - 274 * moved, 84 + 14 * moved, 236 + 40 * moved, 138 - 6 * moved), night, "notes")
            for a, b, text in talking:
                if a - .6 < t < b + 1:
                    subtitle(p, text, min(ease((t - a + .6) / .25), ease((b + 1 - t) / .3)))
        picture = paint(pill, W, H, SCALE, behind)
        begun or begun.append(picture)
        if t > 15.4:                            # and round it goes
            p = QPainter(picture)
            p.setOpacity(ease((t - 15.4) / .55))
            p.drawImage(0, 0, begun[0])
            p.end()
        return picture
    film("sky.gif", (round(W * SCALE), round(H * SCALE)), 16, frame)


def dancing() -> None:
    from sky.face.dance import Dancer
    pill, width, height, scale, speed = bar("waves", 55), 340, 190, 1.4, 125
    pill._dancer = Dancer(random.Random(3))
    clock = [0.0]
    pill.dance(SimpleNamespace(pulse=lambda now: Pulse(clock[0] * speed / 60, 1.0, .8, 0, tuple(.35 + .3 * math.sin(clock[0] * 6 + n) for n in range(9)), speed / 60)), "dance")

    def behind(p: QPainter) -> None:
        p.fillRect(QRectF(0, 0, width, height), QColor("#1c1f3a"))

    def frame(t: float) -> QImage:
        for _ in range(3):
            clock[0] += 1 / FPS / 3
            pill.advance(1 / FPS / 3)
        pill._timer.stop()
        return paint(pill, width, height, scale, behind)
    for _ in range(FPS * 2):            # it is on the floor when the film begins
        frame(0)
    film("dance.gif", (round(width * scale), round(height * scale)), 16 * 60 / speed, frame)


class Owner(QObject):
    """Stands in for the app behind the settings."""
    dressed, replied = Signal(), Signal()

    def __init__(self, **settings) -> None:
        super().__init__()
        self.settings = Settings(ears=True, wake=True, brain="claude", updates=True, **settings)
        self.ears = self.backdrop = None
        self.staying, self.hat = False, ""
        self.mouth = SimpleNamespace(natural=SimpleNamespace(possible=True, installed=lambda: True))

    def can_update(self) -> bool: return True


def page(name: str, **settings) -> QImage:
    owner = Owner(**settings)
    theme.dress(owner.settings.hue, owner.settings.vivid)
    shown = SettingsWindow(owner)
    shown.refresh = lambda: None
    shown._show_status(SimpleNamespace(ok=True, label="Claude Code", detail="Signed in", fix=""))
    shown._show_brain_rows()
    shown.show()
    shown.go(shown._names.index(name))
    qt.processEvents(), qt.processEvents()
    picture = QImage(shown.width() * 2, shown.height() * 2, QImage.Format.Format_ARGB32_Premultiplied)
    picture.setDevicePixelRatio(2)
    picture.fill(Qt.GlobalColor.transparent)
    shown.render(picture, QPoint())
    shown.close()
    return picture


def settings() -> None:
    memory.write(["starfish on Discord is my friend Nora", "My work folder is D:\\Projects"])
    routines.write(["game time: open Discord, open Steam, volume 40", "good night: pause the music, lock the PC"])
    replies.keep("how high is mount everest", "Mount Everest is 8,849 meters high.", True)
    pictures = [page("What I can do", hue=205), page("Looks", hue=55)]
    w, h = pictures[0].width(), pictures[0].height()
    out = QImage(w * 2, h, QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    for n, picture in enumerate(pictures):
        picture.setDevicePixelRatio(1)
        p.drawImage(n * w, 0, picture)
    p.end()
    out = out.scaledToWidth(1840, Qt.TransformationMode.SmoothTransformation)
    out.save(str(HERE / "settings.png"))
    print(f"settings.png: {(HERE / 'settings.png').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    wanted = sys.argv[1:] or ["at_work", "dancing", "settings"]
    for name in wanted:
        {"at_work": at_work, "dancing": dancing, "settings": settings}[name]()
