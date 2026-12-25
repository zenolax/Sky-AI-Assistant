"""Plays a live wallpaper: it fills the screen and never stops changing. Give it the place of the window that lies on it,
left top right bottom: there it has a hole, because Wine has its own ideas about what is on top."""
import itertools
import sys

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QRegion
from PySide6.QtWidgets import QApplication, QWidget


class Wallpaper(QWidget):
    step = 0

    def paintEvent(self, _event):
        painter = QPainter(self)
        for n, (x, y) in enumerate(itertools.product(range(0, self.width(), 40), range(0, self.height(), 40))):
            painter.fillRect(QRect(x, y, 40, 40), QColor.fromHsv((n * 37 + self.step * 53) % 360, 200, (n * 91 + self.step * 67) % 256))


app = QApplication([])
paper = Wallpaper(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
paper.setWindowTitle("Restless wallpaper")
paper.setGeometry(app.primaryScreen().geometry())
left, top, right, bottom = map(int, sys.argv[1:5])
paper.setMask(QRegion(paper.rect()) - QRegion(QRect(QPoint(left, top), QPoint(right - 1, bottom - 1))))
timer = QTimer()
timer.timeout.connect(lambda: (setattr(paper, "step", paper.step + 1), paper.update()))
timer.start(40)
paper.show()
app.exec()
