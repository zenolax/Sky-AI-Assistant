"""Boiling down what UI Automation reports, and never getting stuck on it."""
import random
import threading
import time

import pytest

from sky.contracts import Interrupted, Rect
from sky.control import Control
from sky.hands import elements as el
from sky.hands.elements import Raw, boil_down, is_secret, looks_empty, readable_id, reading_order, to_element

WINDOW = Rect(0, 0, 1000, 800)


def boil(*raws, clips=(WINDOW,), showing=lambda rect, layer: rect):
    return boil_down(list(raws), list(clips), showing)


def raw(type_, x, y, w, h, name="", **more):
    return Raw(type_, Rect(x, y, x + w, y + h), name, **more)


def said(found):
    return [(e.role, e.name) for e in found]


def test_reading_order_is_rows_then_left_to_right():
    boxes = [Rect(300, 12, 400, 40), Rect(10, 10, 100, 40), Rect(120, 14, 200, 34), Rect(10, 60, 100, 90),
             Rect(500, 58, 600, 95), Rect(10, 100, 700, 700), Rect(750, 104, 800, 130), Rect(750, 300, 800, 330)]
    shuffled = boxes[:]
    random.Random(4).shuffle(shuffled)
    order = [boxes.index(b) for b in reading_order(shuffled, lambda b: b)]
    assert order == [1, 2, 0, 3, 4, 5, 6, 7]


def test_a_link_and_its_text_are_one_thing():
    found = boil(raw(el.LINK, 10, 10, 200, 20, "Read more"), raw(el.TEXT, 12, 12, 100, 16, "Read more"),
                 raw(el.TEXT, 10, 50, 300, 16, "Some news"))
    assert said(found) == [("link", "Read more"), ("text", "Some news")]
    assert [e.id for e in found] == [1, 2] and [e.clickable for e in found] == [True, False]


def test_an_entry_and_the_link_in_it_are_one_thing_but_its_buttons_stay():
    found = boil(raw(el.LIST_ITEM, 0, 0, 300, 40, "Bob", selected=True), raw(el.LINK, 10, 5, 80, 30, "Bob"),
                 raw(el.BUTTON, 200, 5, 60, 30, "Delete"), raw(el.TEXT, 205, 10, 50, 20, "Delete"))
    assert said(found) == [("link", "Bob"), ("button", "Delete")]
    assert found[0].state == "selected"


def test_nameless_things_take_a_name_from_inside_or_from_their_help_or_go():
    found = boil(raw(el.BUTTON, 0, 0, 100, 30), raw(el.TEXT, 5, 5, 60, 20, "Settings"),
                 raw(el.BUTTON, 200, 0, 30, 30, help="Refresh the list"), raw(el.BUTTON, 300, 0, 30, 30, id="CloseButton"),
                 raw(el.BUTTON, 400, 0, 30, 30, id="view_1234567"), raw(el.EDIT, 500, 0, 200, 30),
                 raw(el.IMAGE, 800, 0, 30, 30), raw(el.TEXT, 850, 0, 30, 30, "•"))
    assert said(found) == [("button", "Settings"), ("button", "Refresh the list"), ("button", "Close Button"), ("edit", "")]


def test_an_icon_button_in_a_named_row_keeps_its_own_name():
    found = boil(raw(el.LIST_ITEM, 0, 0, 500, 40, "Song one"), raw(el.BUTTON, 450, 5, 30, 30, help="Play"),
                 raw(el.CHECKBOX, 5, 10, 20, 20, toggle=0))
    assert said(found) == [("list item", "Song one"), ("checkbox", ""), ("button", "Play")]
    assert found[1].state == "unchecked"


def test_web_pages_keep_their_text_and_only_real_controls_are_clickable():
    web = {"framework": "Chrome"}
    found = boil(raw(el.DOCUMENT, 0, 60, 1000, 740, "News - Example", value="https://example.com/", **web),
                 raw(el.TEXT, 10, 70, 90, 20, "News", **web), raw(el.LIST_ITEM, 10, 100, 500, 20, **web),
                 raw(el.TEXT, 20, 100, 300, 20, "a bullet point", **web), raw(el.DATA_ITEM, 10, 130, 90, 20, "42", **web),
                 raw(el.TEXT, 12, 132, 20, 16, "42", **web), raw(el.LIST_ITEM, 10, 160, 90, 20, "Option", selected=True, **web),
                 raw(el.GROUP, 10, 200, 200, 60, invokable=True, **web), raw(el.TEXT, 20, 210, 100, 20, "Add to cart", **web),
                 raw(el.GROUP, 300, 200, 600, 400, invokable=True, **web),
                 *[raw(el.TEXT, 310, 210 + n * 30, 300, 20, f"sentence {n}", **web) for n in range(8)])
    assert [n for _, n in said(found) if not n.startswith("sentence")] == [
        "News - Example", "News", "a bullet point", "42", "Option", "Add to cart"]
    assert [e.name for e in found if e.clickable] == ["Option", "Add to cart"] and len(found) == 14
    assert found[0].value == "https://example.com/"


def test_the_edit_in_a_combo_box_is_the_one_to_keep():
    found = boil(raw(el.COMBO, 0, 0, 300, 30, "File name:", value="a.txt", expanded=0),
                 raw(el.EDIT, 2, 2, 270, 26, "File name:", value="a.txt"), raw(el.BUTTON, 272, 2, 26, 26, "Open"))
    assert said(found) == [("edit", "File name:"), ("button", "Open")] and found[0].value == "a.txt"


def test_scroll_bars_title_menus_and_frames_are_left_out():
    found = boil(raw(el.SCROLLBAR, 980, 0, 20, 800), raw(el.BUTTON, 980, 0, 20, 20, "Line up"), raw(el.THUMB, 980, 50, 20, 90, "Position"),
                 raw(el.TITLE_BAR, 0, 0, 900, 30, "My window"), raw(el.MENU_ITEM, 4, 4, 22, 22, "System"),
                 raw(el.BUTTON, 850, 0, 40, 30, "Close"), raw(el.PANE, 0, 0, 1000, 800, "everything", invokable=True))
    assert said(found) == [("button", "Close")]


def test_only_what_is_visible_counts_and_only_its_visible_part():
    found = boil(raw(el.BUTTON, 950, 10, 100, 30, "Half out"), raw(el.BUTTON, 1200, 10, 100, 30, "Out"),
                 raw(el.BUTTON, 10, 10, 0, 0, "Nothing"), raw(el.BUTTON, 10, 200, 100, 30, "Covered"),
                 showing=lambda rect, layer: None if rect.top == 200 else rect)
    assert said(found) == [("button", "Half out")] and found[0].rect == Rect(950, 10, 1000, 40)


def test_menus_come_first_and_survive_the_trimming():
    window = [raw(el.BUTTON, x * 50, y * 25, 45, 20, f"b{x}.{y}", layer=1) for x in range(20) for y in range(30)]
    menu = [raw(el.MENU_ITEM, 100, 100 + n * 30, 200, 28, f"item {n}") for n in range(10)]
    texts = [raw(el.TEXT, x * 100, 760 + y, 90, 8, f"text {x} {y}", layer=1) for x in range(9) for y in range(0, 40, 9)]
    started = time.perf_counter()
    found = boil(*window, *menu, *texts, clips=(Rect(90, 90, 310, 410), WINDOW))
    assert time.perf_counter() - started < 0.5
    assert said(found)[:10] == [("menu item", f"item {n}") for n in range(10)]
    assert sum(e.clickable for e in found) == el.MOST_CLICKABLE and sum(not e.clickable for e in found) <= el.MOST_TEXT
    assert [e.id for e in found] == list(range(1, len(found) + 1))


def test_forms_and_the_focus_are_never_trimmed_away():
    files = [raw(el.LIST_ITEM, 0, n * 4, 400, 4, f"file {n}") for n in range(190)]
    found = boil(*files, raw(el.EDIT, 500, 770, 200, 24, "Search"), raw(el.BUTTON, 800, 770, 80, 24, "Go"),
                 raw(el.LIST_ITEM, 0, 790, 400, 4, "last file", focused=True))
    assert {"Search", "Go", "last file"} <= {e.name for e in found}


def test_states_and_values():
    assert to_element(raw(el.CHECKBOX, 0, 0, 9, 9, "a", toggle=1, enabled=False)).state == "checked, disabled"
    assert to_element(raw(el.CHECKBOX, 0, 0, 9, 9, "a", toggle=2)).state == ""
    assert to_element(raw(el.TREE_ITEM, 0, 0, 9, 9, "a", selected=True, expanded=0)).state == "selected, collapsed"
    assert to_element(raw(el.TREE_ITEM, 0, 0, 9, 9, "a", selected=False, expanded=3)).state == ""
    e = to_element(raw(el.EDIT, 0, 0, 9, 9, "n" * 300, value="line\nline" * 60))
    assert len(e.name) == 100 and len(e.value) == 200 and "\n" not in e.value
    assert to_element(raw(el.DOCUMENT, 0, 0, 9, 9, "News", framework="Chrome", value="https://x.y")).role == "document"
    assert to_element(raw(el.DOCUMENT, 0, 0, 9, 9, "Text editor", framework="Win32")).role == "edit"
    assert to_element(raw(el.BUTTON, 0, 0, 9, 9, "Wi-Fi", cls="ToggleSwitch", toggle=1)).role == "switch"


@pytest.mark.parametrize("name, secret", [
    ("Password", True), ("Enter your password", True), ("Confirm new password:", True), ("Wi-Fi password", True),
    ("Passwort", True), ("密码", True), ("Password *", True), ("Search passwords", False), ("Password hint", False),
    ("Name", False), ("", False), ("Forgot password?", False)])
def test_password_boxes_stay_secret_even_when_shown(name, secret):
    box = raw(el.EDIT, 0, 0, 100, 20, name, value="hunter2")
    assert is_secret(box) is secret
    assert to_element(box).password is secret and to_element(box).value == ("" if secret else "hunter2")
    assert to_element(box._replace(password=True)).value == ""


def test_ids_worth_showing():
    assert readable_id("btnSaveFile") == "btn Save File" and readable_id("minimize-button") == "minimize button"
    assert readable_id("QApplication.MainWindow.refresh") == "refresh"
    assert not any(map(readable_id, ("1001", "", "radix-:r1:", "a8f3c2d19b", "x", "view_12", "f" * 60, "QApplication.QWidget.QPushButton")))


def test_a_sleeping_browser_is_recognised():
    page = raw(el.DOCUMENT, 0, 100, 1000, 700, "Page")
    links = [raw(el.LINK, 10, 200 + n * 20, 100, 18, f"l{n}") for n in range(3)]
    assert looks_empty([]) and looks_empty([page]) and looks_empty([raw(el.BUTTON, 0, 0, 30, 30, "Back")] * 30)
    assert not looks_empty([page, *links])


class FakeAutomation:
    def __init__(self, hang=()):
        self.hang = hang

    def list(self, layers):
        if layers[-1][0] in self.hang:
            time.sleep(1.0)
        return [raw(el.BUTTON, 0, 0, 10, 10, "ok")]


def test_a_hanging_window_costs_one_timeout_and_is_left_alone_for_a_while(monkeypatch):
    monkeypatch.setattr(el, "user32", type("U", (), {"IsHungAppWindow": staticmethod(lambda h: 0)}))
    made = []
    reader = el.Reader(0.15, lambda: made.append(1) or FakeAutomation(hang=(7,)))
    control = Control()

    def look(handle):
        started = time.monotonic()
        got = reader.finish(reader.begin([(handle, "", WINDOW)]), handle, control)
        return got, time.monotonic() - started

    assert look(1)[0] and len(made) == 1
    got, took = look(7)
    assert got is None and took < 0.4
    assert [look(7) for _ in range(3)] and all(look(1)[0] for _ in range(2))         # skipped, others fine
    assert len(made) == 2                                                            # one fresh thread, no more
    got, took = look(7)
    assert got is None and took > 0.1                                                # tried again after three looks


def test_stop_does_not_wait_for_a_slow_window(monkeypatch):
    monkeypatch.setattr(el, "user32", type("U", (), {"IsHungAppWindow": staticmethod(lambda h: 0)}))
    reader, control = el.Reader(2.5, lambda: FakeAutomation(hang=(7,))), Control()
    control.begin()
    threading.Timer(0.1, control.stop).start()
    started = time.monotonic()
    with pytest.raises(Interrupted):
        reader.finish(reader.begin([(7, "", WINDOW)]), 7, control)
    assert time.monotonic() - started < 0.4


def test_a_broken_ui_automation_is_no_drama(monkeypatch):
    monkeypatch.setattr(el, "user32", type("U", (), {"IsHungAppWindow": staticmethod(lambda h: 0)}))
    def broken(): raise OSError("no")
    reader = el.Reader(0.2, broken)
    for _ in range(3):
        assert reader.finish(reader.begin([(1, "", WINDOW)]), 1, Control()) is None
    assert reader.at(1, 1, Control()) == (None, False)


class FakeControl:
    """Stands in for a UI Automation element, with the names comtypes gives them."""
    def __init__(self, type_, name="", parent=None, **values):
        self.CachedControlType, self.CachedName, self.parent = type_, name, parent
        self.CachedBoundingRectangle = Rect(0, 0, 50, 20)
        self.values, self.asked = values, []

    def GetCachedPropertyValueEx(self, number, strict):
        self.asked.append(number)
        return self.values.get(str(number), object())


def _point(control):
    automation = object.__new__(el.Automation)
    automation._error, automation._full = ValueError, None
    automation._uia = type("U", (), {"ElementFromPointBuildCache": staticmethod(lambda p, c: control)})
    automation._parents = type("W", (), {"GetParentElementBuildCache": staticmethod(lambda c, r: c.parent)})
    return automation.at(5, 5)


def test_a_point_on_a_word_finds_the_button_around_it():
    window = FakeControl(50032, "Discord")
    assert _point(FakeControl(el.TEXT, "Send", FakeControl(el.BUTTON, "", window))).type == el.BUTTON
    assert _point(FakeControl(el.TEXT, "Send", FakeControl(el.BUTTON, "", window))).name == "Send"
    assert _point(FakeControl(el.IMAGE, "", FakeControl(el.BUTTON, "Delete", window))).name == "Delete"
    assert _point(FakeControl(el.TEXT, "Just words", FakeControl(el.PANE, "", window))).name == "Just words"
    assert _point(None) is None


@pytest.mark.parametrize("modern", [True, False])
def test_going_straight_to_something_out_of_sight(modern):
    """The nearest one in the asked direction, or else the nearest at all. Windows' own lists don't say where a hidden
    row is, so there it has to be the only one with that name."""
    def thing(name, top, height=20, able=True):
        control = FakeControl(el.LIST_ITEM, name)
        control.CachedBoundingRectangle = Rect(100, top, 200, top + height)
        control.QueryInterface = lambda _: control
        control.GetCurrentPattern = lambda number: control if number == 10017 and able else None
        control.ScrollIntoView = lambda: went.append((name, top))
        return control

    def asked(*things, down=True, text="row 6"):
        went.clear()
        found = type("F", (), {"Length": len(things), "GetElement": staticmethod(lambda n: things[n])})
        window = type("W", (), {"FindAllBuildCache": staticmethod(lambda *_: found if things else None)})
        def condition(*what):
            if not modern:
                raise ValueError("this Windows only knows whole names")
        automation = object.__new__(el.Automation)
        automation._error, automation._full, automation._scrolls_to = ValueError, None, None
        automation._uia = type("U", (), {"CreatePropertyConditionEx": staticmethod(condition), "CreateAndCondition": staticmethod(lambda *_: 1),
                                         "CreatePropertyCondition": staticmethod(lambda *_: 1),
                                         "ElementFromHandle": staticmethod(lambda _: window)})
        return automation.reveal(1, text, (150, 300), down)

    went = []
    assert asked(thing("Row 60", 500), thing("Row 6", 900), thing("Row 6", 700), thing("Row 6", 280)) and went == [("Row 6", 700)]
    assert asked(thing("Row 6", 700), thing("My row 6!", 100), thing("Row 6", 20), down=False) and went == [("My row 6!", 100)]
    assert asked(thing("Row 6", 40)) and went == [("Row 6", 40)]            # it was the other way
    assert asked(thing("Row 6", 400, able=False), thing("Row 6", 700)) and went == [("Row 6", 700)]     # its label can't
    assert asked(thing("Row 60", 0, height=0), thing("Row 6", 0, height=0)) and went == [("Row 6", 0)]
    assert not asked(thing("Row 6", 0, height=0), thing("Row 6", 0, height=0)) and not asked() and went == []


def test_the_value_of_a_password_box_is_never_even_asked_for():
    box = FakeControl(el.EDIT, "Secret thing", **{str(el.P_PASSWORD): True, str(el.P_VALUE): "hunter2"})
    found = _point(box)
    assert found.password and found.value == "" and el.P_VALUE not in box.asked
    box = FakeControl(el.EDIT, "Name", **{str(el.P_VALUE): "Ada"})
    assert _point(box).value == "Ada"


def test_a_box_that_will_not_say_what_it_holds():
    assert "unreadable" in to_element(raw(el.DOCUMENT, 0, 0, 9, 9, "Page 1 content", mute=True)).state
    assert to_element(raw(el.EDIT, 0, 0, 9, 9, "Name")).state == "" and to_element(raw(el.EDIT, 0, 0, 9, 9, "Password", mute=True)).state == ""
    page = to_element(raw(el.DOCUMENT, 0, 0, 9, 9, "New post", framework="Chrome", read_only=False))
    assert page.role == "document" and page.state == "editable"
    assert to_element(raw(el.DOCUMENT, 0, 0, 9, 9, "News", framework="Chrome", read_only=True)).state == ""


def test_rows_that_are_scrolled_out_of_sight():
    """A list shows ten rows, but its first and last may be cut off. Clicking the middle of such a row hits nothing."""
    frame = raw(el.SCROLLS[0], 100, 100, 200, 160)
    row = lambda n, top: raw(el.LIST_ITEM, 101, top, 180, 16, f"Row {n}")
    seen = boil_down([frame, row(1, 90), row(2, 106), row(3, 122), row(4, 250), row(5, 257)], [Rect(0, 0, 900, 900)], lambda r, _: r)
    assert [e.name for e in seen] == ["Row 2", "Row 3", "Row 4"]
    assert seen[-1].rect == Rect(101, 250, 281, 260)                    # only the part that can be seen
    web = boil_down([frame, row(1, 90)._replace(framework="Chrome", focusable=True)], [Rect(0, 0, 900, 900)], lambda r, _: r)
    assert [e.name for e in web] == ["Row 1"]                           # browsers do that themselves


def test_the_beginning_and_the_end_of_a_long_text():
    assert el.gist("short\n text") == "short text"
    long = el.gist("Dear Ann, " + "bla " * 300 + "Yours, Bob")
    assert long.startswith("Dear Ann, bla") and long.endswith("Yours, Bob") and " … " in long and len(long) <= 200
    assert el.gist("a" * 3000 + "z" * 3000).endswith("z")


def _typing_in(*chain, marked=None, before=None):
    """Where the cursor is: a box, and what is around it. The last of them knows about the text."""
    controls = [FakeControl(kind, name, **{str(el.P_PASSWORD): secret}) for kind, name, secret in chain]
    for inner, outer in zip(controls, controls[1:]):
        inner.parent = outer

    class Range:
        def __init__(self, text): self.text = text
        def GetText(self, most): return self.text
        def Clone(self): return Range("")
        def MoveEndpointByUnit(self, end, unit, by): self.text = before; return -len(before)

    ranges = type("R", (), {"Length": 1, "GetElement": staticmethod(lambda n: Range(marked))})
    for control in controls:
        control.GetCurrentPattern = lambda number: None
    if marked is not None:
        pattern = type("P", (), {"QueryInterface": lambda self, kind: self, "GetSelection": lambda self: ranges})()
        controls[-1].GetCurrentPattern = lambda number: pattern if number == 10014 else None
    automation = object.__new__(el.Automation)
    automation._error, automation._full, automation._text = ValueError, None, None
    automation._uia = type("U", (), {"GetFocusedElementBuildCache": staticmethod(lambda r: controls[0])})
    automation._parents = type("W", (), {"GetParentElementBuildCache": staticmethod(lambda c, r: c.parent)})
    return automation.at_cursor()


def test_where_somebody_types():
    assert _typing_in((el.EDIT, "Message", False), marked="two  words\r\n") == el.Cursor(False, "two words")
    assert _typing_in((el.GROUP, "", False), (el.DOCUMENT, "Page", False), marked="The owl") == el.Cursor(False, "The owl")
    assert _typing_in((el.EDIT, "Message", False), marked="", before="x") == el.Cursor(False, "", "x")
    assert _typing_in((el.EDIT, "Message", False), marked="", before="") == el.Cursor(False, "", "")
    assert _typing_in((el.EDIT, "Message", False)) == el.Cursor(False, None, None), "it doesn't say"
    assert _typing_in((el.EDIT, "Password", True), marked="hunter2") == el.Cursor(True, None, None)
    assert _typing_in((el.EDIT, "Enter your password", False), marked="hunter2") == el.Cursor(True, None, None)


@pytest.mark.parametrize("kind, read_only, takes", [(el.EDIT, None, True), (el.EDIT, False, True), (el.EDIT, True, False), (el.DOCUMENT, True, False), (el.DOCUMENT, None, True), (el.LIST_ITEM, None, False),
                                                    (el.BUTTON, None, False), (el.PANE, None, True), (el.DATA_ITEM, None, True), (el.GROUP, None, True)])
def test_where_nobody_can_write(kind, read_only, takes):
    assert el.takes_text(raw(kind, 0, 0, 9, 9, "x", read_only=read_only)) is takes
    assert el.takes_text(raw(el.DOCUMENT, 0, 0, 9, 9, "New Tab", read_only=True, framework="Chrome")), "nobody knows what is in there yet"
