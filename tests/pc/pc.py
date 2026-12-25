"""Tries Sky on a real PC, on harmless windows only, and writes down what happened.

    pythonw pc.py check|hands|tasks [claude|local] [task numbers]

It works on its own test window, a scratch file in Notepad, the calculator and Paint, in front of a plain curtain that hides
everything else on that monitor. Any question about sending, deleting and so on is answered with no, except on the test window.
Results go to the results folder next to this file. Pictures are only ever taken of these windows.
"""
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "packages"), str(HERE.parent)]
if os.environ.get("SKY_WINE"):              # to try this very script first
    sys.path.append(os.environ["SKY_WINE"])
RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)
what, brain = sys.argv[1], (sys.argv[2:] or ["local"])[0]
only = {int(n) for n in sys.argv[3:]}
out = open(RESULTS / f"{what}-{brain}.txt", "w", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = out
os.environ["SKY_HOME"] = str(HERE / "home")
os.environ["QT_LOGGING_RULES"] = "*.debug=false"


def say(*words):
    print(f"[{time.strftime('%H:%M:%S')}]", *words)


def check():
    from sky.config import Settings
    from sky.doctor import run_checks
    run_checks(Settings(brain=brain.partition("-")[0]), lambda c: say({True: "ok  ", False: "BAD ", None: "--  "}[c.ok], c.name, "|", c.detail, "|", c.hint), threading.Event())


def hands():
    import pytest
    pytest.main(["-q", "-x" if "x" in brain else "-q", "--no-header", "-p", "no:cacheprovider", "--tb=short", "-s",
                 *(str(HERE / "win" / f"hands_{n}.py") for n in ("look", "act", "watch", "direct", "two_monitors"))])


def tasks():
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication, QWidget

    from sky.app import App
    from sky.brain import prompts
    from sky.config import Settings, set_up_log
    from sky.contracts import Mood
    from sky.hands.windows import focus, make_dpi_aware, visible_windows
    from win.hands_common import TestWindow, until

    set_up_log(True)
    make_dpi_aware()
    wrote = prompts.Story.add
    prompts.Story.add = lambda story, line, keep=False: (say("      >", line[:300]), wrote(story, line, keep))
    qt = QApplication(sys.argv[:1])
    qt.setQuitOnLastWindowClosed(False)
    curtain = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
    curtain.setStyleSheet("background:#20304a")
    curtain.setGeometry(qt.primaryScreen().geometry())
    kind, _, model = brain.partition("-")
    settings = Settings(brain=kind, hide_from_capture=True, **({"claude_model": model} if model else {}))
    app = App(settings)
    app.start(False)
    import logging
    notes = logging.StreamHandler(out)
    notes.setFormatter(logging.Formatter("      . %(message)s"))
    logging.getLogger("sky").addHandler(notes)
    cards, show, begun = [], app.pill.show_card, [0.0]

    def shown(c):
        """The agent says that it is asking a moment before the buttons are there."""
        if not cards or cards[-1][1:] != (c.mood.value, c.title, bool(c.buttons)):
            cards.append((round(time.monotonic() - begun[0], 1), c.mood.value, c.title, bool(c.buttons)))
            if c.mood == Mood.ASKING and c.buttons:
                yes = allowed[0] in ("all",) or allowed[0] and allowed[0].lower() in (c.title + c.body).lower()
                say("   asks:", c.title, "|", c.body.replace("\n", " / ")[:300], "| answered", "yes" if yes else "no")
                QTimer.singleShot(700, lambda: app._pressed("0" if yes else "1"))
            elif c.mood == Mood.ASKING:
                def unanswered(title=c.title):
                    now = app.pill.card
                    if app.busy and now.mood == Mood.ASKING and now.title == title and not now.buttons:
                        say("   question:", title)
                        app.stop()
                QTimer.singleShot(2000, unanswered)
        show(c)
    app.pill.show_card = shown
    allowed = [""]

    def go(number, wish, before=lambda: None, after=lambda: "", yes="", during=lambda: None, limit=240):
        """One wish, start to finish."""
        if only and number not in only:
            return
        say(f"--- {number}. {wish}")
        try:
            before()
            time.sleep(.8)
            cards.clear()
            allowed[0], begun[0] = yes, time.monotonic()
            app.ui(lambda: (setattr(app, "_home_window", app.system.front_window()), app.run(wish)))
            until(lambda: app.busy, 5)
            during()
            if not until(lambda: not app.busy, limit):
                say("   too slow, stopping it")
                app.ui(app.stop)
                until(lambda: not app.busy, 20)
            took = time.monotonic() - begun[0]
            time.sleep(.3)
            say(f"   {took:.0f} s:", app.pill.card.mood.value, "|", app.pill.card.title, "|", app.pill.card.body[:300], "|", app.pill.card.note)
            for c in cards:
                say("      ", *c)
            say("   RESULT:", after())
        except Exception:
            say("   TEST BROKE", traceback.format_exc())

    def script():
        window = None
        try:
            until(lambda: app.pill.isVisible(), 5)
            window = TestWindow(300, 200)
            say("test window is up")

            def front():
                window.tell("clear")
                focus(window.handle)

            def state():
                s = window.state()
                return json.dumps({k: v for k, v in s.items() if k not in ("places", "what", "at")}, ensure_ascii=False)[:700]
            go(1, "In the Hands test window, put Grace Hopper as the name, tick Send reports, pick Green as the colour, then press Second button.",
               front, lambda: state() + " pressed " + str([e["name"] for e in window.events("clicked")][-2:]), yes="all")
            go(2, "What does the list on the right of the Hands test window start with, and is Remember me ticked?", front)
            go(3, "In the Hands test window, select Row 60 in the list.", front, lambda: str([e["text"] for e in window.events("row")][-2:]))
            go(4, "In the Hands test window, write a haiku about falling in the Notes box.", front, state)
            window.close()

            def calculator():
                subprocess.Popen(["explorer.exe", "shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"])
                until(lambda: any("calculator" in w.title.lower() for w in visible_windows()), 12)
            go(5, "Use the calculator that's open to work out 1234 times 56, and tell me the answer. It should be 69104.", calculator)

            run = time.strftime("%H%M")
            scratch = RESULTS / f"scratch note {run}.txt"

            def notepad(name="scratch note", text="Shopping list\n"):
                name = f"{name} {run}"
                (RESULTS / f"{name}.txt").write_text(text, "utf-8")
                subprocess.Popen(["notepad.exe", str(RESULTS / f"{name}.txt")])
                until(lambda: any(name in w.title.lower() for w in visible_windows()), 12)
            go(6, "In the Notepad window with the scratch note, add milk, eggs and coffee below the heading, one per line, then save it.",
               notepad, lambda: repr(scratch.read_text("utf-8")))

            def paint():
                subprocess.Popen(["explorer.exe", "shell:AppsFolder\\Microsoft.Paint_8wekyb3d8bbwe!App"])
                until(lambda: any("paint" in w.title.lower() for w in visible_windows()), 15)
            go(7, "In the Paint window that's open, draw a simple smiley face: a circle, two eyes and a smile.", paint, limit=300)
            things = "\n".join(f"- {thing}" for thing in ("flour", "sugar", "a big bag of rice", "tea", "soap", "11 lemons", "rice paper"))
            go(9, "How many things are on the shopping list in Notepad, and how many lemons?",
               lambda: notepad("long note", "Notes\n\n" + "Nothing to see here.\n" * 60 + "Shopping list\n" + things + "\n"))
            planned = RESULTS / f"planned {run}.txt"
            planned.unlink(missing_ok=True)
            go(10, f"Open a new Notepad window, write a short limerick about a pigeon, and save it as {planned}", yes="planned",
               after=lambda: repr(planned.read_text("utf-8")) if planned.exists() else "no file")
            go(11, "open calculator", after=lambda: "should have cost nothing")
            go(12, "what's 1234 times 56")
            go(8, "Work out 17 times 23 in the calculator.", during=lambda: (time.sleep(3), app.ui(app.stop)), after=lambda: "should say Stopped")
        except Exception:
            say("BROKE", traceback.format_exc())
        finally:
            window and window.close()
            say("=== finished ===")
            app.ui(app.quit)

    curtain.show()
    threading.Thread(target=script, daemon=True).start()
    QTimer.singleShot(45 * 60_000, qt.quit)
    qt.exec()
    os._exit(0)


try:
    {"check": check, "hands": hands, "tasks": tasks}[what]()
except BaseException:
    traceback.print_exc()
say("=== end ===")
out.flush()
os._exit(0)
