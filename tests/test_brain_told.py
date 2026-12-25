"""Saying as little as possible to a brain that remembers, without leaving anything out."""
from dataclasses import replace

from sky.brain.told import Told, _ranges
from sky.contracts import Element, Rect, Screen, Window

NOTEPAD = Window(7, "Untitled - Notepad", "notepad.exe", Rect(0, 0, 1000, 800), "Notepad")
SAVE_AS = Window(8, "Save as", "notepad.exe", Rect(200, 200, 700, 600), "#32770")


def el(role, name, x, y, value="", state="", focused=False, password=False):
    return Element(0, role, name, Rect(x, y, x + 80, y + 20), value, state, focused, password, role not in ("text", "image", "document"))


def show(*elements, window=NOTEPAD, **more):
    return Screen(window, elements=elements, monitor=Rect(0, 0, 1920, 1080), **more)


FORM = (el("text", "Sign up", 10, 10), el("edit", "First name", 10, 50, focused=True), el("edit", "Last name", 110, 50, "Doe"),
        el("checkbox", "Send news", 10, 90, state="checked"), el("radio button", "Monthly", 110, 90, state="unchecked"),
        el("combo box", "Country", 10, 130, "US", "collapsed"), el("edit", "Password", 110, 130, password=True),
        el("button", "Sign up", 10, 170), el("link", "Terms", 110, 170, state="disabled"))


def told(t, screen, picture=False):
    screen = t.number(screen)
    return screen, t.scene(screen, (1280, 720), picture)


def test_the_first_list_is_complete_and_laid_out_like_the_screen():
    _, text = told(Told(), show(*FORM))
    assert text == """SCREEN: Notepad, window "Untitled - Notepad"
CONTROLS
"Sign up"
2 edit "First name" focused  3 edit "Last name" = "Doe"
4 [x] "Send news"  5 ( ) "Monthly"
6 combo "Country" = "US"  7 edit "Password" password, only the user can fill this in
8 "Sign up"  9 "Terms" disabled"""


def test_afterwards_only_what_changed():
    t = Told()
    told(t, show(*FORM))
    _, text = told(t, show(*FORM))
    assert text.endswith("CONTROLS: the ones you know, nothing new.")
    after = (FORM[0], replace(FORM[1], value="Ann", focused=False), replace(FORM[2], focused=True), *FORM[4:], el("text", "Looks good", 10, 210))
    screen, text = told(t, show(*after))
    assert text.endswith("""CONTROLS: the ones you know, and new or different:
2 edit "First name" = "Ann"  3 edit "Last name" = "Doe" focused
"Looks good"
Gone: 4""")
    assert screen.element(8).name == "Sign up" and screen.element(4) is None        # numbers stay what they are


def test_another_window_and_back():
    t = Told()
    told(t, show(*FORM))
    _, text = told(t, show(el("edit", "File name:", 210, 300, "x.txt", focused=True), el("button", "Save", 210, 340), window=SAVE_AS))
    assert 'window "Save as"' in text and '10 edit "File name:" = "x.txt" focused' in text and "the ones you know" not in text
    _, text = told(t, show(*FORM))
    assert "the ones you know, nothing new" in text
    for _ in range(9):
        _, text = told(t, show(window=SAVE_AS))
    _, text = told(t, show(*FORM))
    assert "the ones you know" not in text and '8 "Sign up"' in text            # that was too long ago


def test_a_new_page_is_told_in_full():
    t = Told()
    told(t, show(*FORM))
    _, text = told(t, show(*(el("link", f"Story {n}", 10, 30 * n) for n in range(12)), FORM[0]))
    assert "the ones you know" not in text and "Gone" not in text and '"Story 11"' in text


def test_a_name_that_is_there_twice_says_where():
    t = Told()
    rows = (el("button", "Like", 500, 100), el("button", "Like", 500, 300))
    one, text = told(t, show(*rows))
    assert '1 "Like" at 360,73' in text and '2 "Like" at 360,207' in text
    two, _ = told(t, show(*(replace(e, rect=Rect(500, e.rect.top - 50, 580, e.rect.bottom - 50)) for e in rows)))       # scrolled
    assert {e.id for e in one.elements}.isdisjoint(e.id for e in two.elements)      # maybe others: never the same number


def test_a_new_conversation_hears_everything_again():
    t = Told()
    screen, first = told(t, show(*FORM))
    t.forget()
    assert t.scene(screen, (1280, 720), False) == first and t.number(show(*FORM)) == screen
    t.forget(numbers=True)
    assert [e.id for e in t.number(show(*FORM[3:])).elements] == [1, 2, 3, 4, 5, 6]


def test_pictures_and_windows_nobody_can_read():
    t, close = Told(), Rect(0, 0, 1000, 800)
    _, text = told(t, show(elements_ok=False, view=close), picture=True)
    assert "The picture shows this window, 1280x720 pixels." in text and "use click_at" in text
    _, text = told(t, show(elements_ok=False))
    assert "Use look for a picture" in text
    assert "only the desktop" in told(t, Screen(None))[1]


def test_the_other_windows_are_named_once():
    t = Told()
    screen = show(*FORM, windows=(SAVE_AS,))
    assert 'Behind it: "Save as"' in told(t, screen)[1] and "Behind it" not in told(t, screen)[1]
    assert "Behind it: nothing" in told(t, show(*FORM))[1]


def test_ranges():
    assert _ranges([3, 7, 8, 9, 12, 13]) == "3, 7-9, 12-13" and _ranges([]) == "" and _ranges([5]) == "5"


def test_how_much_it_saves():
    """Roughly four characters are a token. The old way sent the whole list and a picture every time."""
    from sky.brain.prompts import controls
    page = show(*(el("link", f"Some headline number {n} about things", 10 + 300 * (n % 3), 20 * (n // 3)) for n in range(100)))
    t = Told()
    first, again = (len(told(t, page)[1]) for _ in range(2))
    old = len(controls(page))
    assert first < 0.85 * old and again < 0.05 * old
