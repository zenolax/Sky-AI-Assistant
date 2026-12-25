"""What it said can be looked up afterwards, and copied."""
import os
import time
from datetime import date, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from sky import config, replies


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    return tmp_path


def test_the_newest_come_first_and_the_oldest_go():
    assert replies.recent() == []
    for n in range(replies.MOST + 5):
        replies.keep(f" what is\n{n} ", f"It is {n}.\n\nReally.", n % 2 == 0, at=1000.0 + n)
    found = replies.recent()
    assert len(found) == replies.MOST and found[0] == (1104.0, "what is 104", "It is 104.\n\nReally.", True) and found[-1].at == 1005.0
    replies.clear()
    assert replies.recent() == []


@pytest.mark.parametrize("asked, said", [("what's my wifi password", "Your Wi-Fi password is sunshine42."), ("read me the card", "It says 4111 1111 1111 1111."),
                                         ("my pin is 4821, type it", "I can't do that."), ("what's my wifi password", "It's sunshine42."), ("read me the security code", "4821")])
def test_secrets_are_not_written_down(home, asked, said):
    replies.keep(asked, said)
    assert replies.recent()[0][1:] == ("", replies.SECRET, True)
    text = (home / "replies.json").read_text("utf-8")
    assert not any(secret in text for secret in ("sunshine42", "4111", "4821"))


@pytest.mark.parametrize("broken", ["", "{", "[1, 2]", '{"a": 1}', '[["x", "y", "z", true]]', "[[1, 2, 3]]", "null"])
def test_a_broken_file_is_an_empty_one(home, broken):
    (home / "replies.json").write_text(broken, "utf-8")
    assert replies.recent() == []
    replies.keep("a", "Zażółć 你好 🎉")
    assert [r.said for r in replies.recent()] == ["Zażółć 你好 🎉"]


def test_a_disk_that_cannot_be_written_to_breaks_nothing(home, monkeypatch):
    monkeypatch.setattr(config, "HOME", home / "file" / "x")
    (home / "file").write_text("")
    replies.keep("a", "b")
    replies.keep("a", "")
    assert replies.recent() == []


# --- the page -----------------------------------------------------------------------------------------

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from sky.face.settings import SettingsWindow
from sky.face.widgets import Copy, Said
from tests.test_face import Owner

DAY = 86400


@pytest.fixture
def window():
    qt = QApplication.instance() or QApplication([])
    w = SettingsWindow(Owner())
    w.refresh = lambda: None
    w.settle = lambda: [qt.processEvents() for _ in range(6)]
    yield w
    w.close()
    w.deleteLater()


def shown(window):
    items = [window.said.itemAt(i).widget() for i in range(window.said.count())]
    return [[label.text() for label in item.findChildren(QLabel)][::2] if isinstance(item, Said) else item.text() for item in items]


def test_the_page_shows_them_and_copies_them(window):
    noon = time.mktime(date.today().timetuple()) + 12 * 3600
    replies.keep("first", "Long ago.", at=noon - 3 * DAY)
    replies.keep("open the pod bay doors", "I'm sorry, I can't.", False, at=noon - DAY)
    replies.keep("what's " + "very " * 60 + "new", "Nothing.\nNothing at all.", at=noon)
    window.present("Replies")
    window.settle()
    before = date.today() - timedelta(days=3)
    assert [row if isinstance(row, str) else row[1] for row in shown(window)] == [
        "Today", "Nothing.\nNothing at all.", "Yesterday", "I'm sorry, I can't.", f"{before:%A}, {before:%B} {before.day}", "Long ago."]
    buttons = window.findChildren(Copy)
    QTest.mouseClick(buttons[0], Qt.MouseButton.LeftButton)
    assert QApplication.clipboard().text() == "Nothing.\nNothing at all." and buttons[0].done and not buttons[1].done
    assert not window.grab().isNull()
    replies.keep("and now?", "Now there is something.", at=noon + 1)
    window.app.replied.emit()
    assert shown(window)[1] == ["and now?", "Now there is something."], "it doesn't have to be opened again"


def test_clearing_takes_two_clicks(window):
    replies.keep("a", "b")
    window.present("Replies")
    window.wipe.click()
    assert window.wipe.text() == "Really?" and replies.recent()
    window._sure.timeout.emit()
    window._sure.stop()
    window.wipe.click()
    assert replies.recent(), "that was too long ago"
    window.wipe.click()
    assert replies.recent() == [] and shown(window)[0].startswith("Nothing yet") and window.wipe.isHidden() and window.wipe.text() == "Clear"


def test_a_hundred_long_ones(window):
    """They come while somebody scrolls, the window stays as big as it is, and nothing jumps away under whoever reads."""
    for n in range(100):
        replies.keep(f"question {n}", f"Answer {n}. " + "And so on, and so forth. " * 30)
    window.present("Replies")
    window.settle()
    size, bar = window.size(), window._place
    assert window.said.count() == 13 and bar.maximum() > 1000
    page = window.pages.currentWidget().widget()
    assert page.layout().totalMinimumHeightForWidth(window.pages.width()) <= window.pages.height()
    replies.keep("news", "Something new.")
    bar.setValue(500)
    window.app.replied.emit()
    window.settle()
    assert bar.value() == 500 and shown(window)[1][0] == "question 99"
    for _ in range(400):
        bar.setValue(bar.value() + 300)
        window.settle()
        if bar.value() == bar.maximum():
            break
    assert window.said.count() == 101 and shown(window)[-1][0] == "question 0" and window.size() == size
    last = window.said.itemAt(100).widget()
    assert last.height() >= last.heightForWidth(last.width())
    bar.setValue(0)
    window.settle()
    assert shown(window)[1] == ["news", "Something new."]


def test_finding_one_again(window):
    from sky.face.widgets import Picture
    for asked, said in (("how high is it", "Mount Everest is 8,849 meters high."), ("a name for a cat", "Miso, Biscuit or Pixel."), ("what does a cat eat", "Mostly meat.")):
        replies.keep(asked, said)
    window.present("Replies")

    def look_for(words):
        window.look_for.setText(words)
        window._show_replies()
        return window.said.count() - 1          # without the day above them
    assert look_for("CAT") == 2 and look_for("everest high") == 1
    heard = []
    window.app.mouth.say = heard.append
    window._show_replies()
    window.said.itemAt(1).widget().findChild(Picture).click()
    assert heard == ["Mount Everest is 8,849 meters high."]
    look_for("dog")
    assert window.said.itemAt(0).widget().text() == "Nothing with these words in it." and not window.wipe.isHidden()



def test_answers_about_passwords_are_no_secret(home):
    for asked, said in (("how do I change my wifi password", "Open the router's page and look under Wireless."), ("which password manager is good", "Bitwarden is free and open source."),
                        ("what's the code of this repo about", "It is a small game.")):
        replies.keep(asked, said)
    assert replies.SECRET not in {reply.said for reply in replies.recent()}
