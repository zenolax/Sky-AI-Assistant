"""Two monitors side by side. Skipped on the test box, which has one; meant for a real PC."""
import io
import os
import sys

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hands_common import Rect, TestWindow, desktop, until, windows  # noqa: E402

windows.make_dpi_aware()
if len(windows.monitors()) < 2:
    pytest.skip("there is only one monitor", allow_module_level=True)


def test_the_second_monitor():
    first, second = windows.monitors()[:2]
    print("\nmonitors", tuple(first), tuple(second))
    d = desktop()
    for x, y in ((first.left, first.top), (second.left, second.top), (second.right - 1, second.bottom - 1), second.center,
                 (first.right - 1, first.bottom - 1)):
        d.hands.move(x, y)
        assert windows.cursor() == (x, y)
    window = TestWindow(second.left + 50, second.top + 40)
    try:
        window.front()
        seen = d.look(True)
        assert seen.monitor == second
        picture = Image.open(io.BytesIO(seen.jpeg))
        assert abs(picture.width / picture.height - seen.area.width / seen.area.height) < 0.02 and seen.area.overlap(second) == seen.area
        button = next(e for e in seen.elements if e.name == "Second button")
        assert button.rect.left >= second.left
        d.click(*button.rect.center)
        assert window.wait("clicked")["name"] == "two"
        x, y = window.places["canvas"].center
        pixel = d._grab(second)[y - second.top, x - second.left, :3]
        assert all(abs(int(a) - b) < 12 for a, b in zip(pixel, (0xFF, 0xE8, 0xDD)))
    finally:
        window.close()
