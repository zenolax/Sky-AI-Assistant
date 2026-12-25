"""The Claude brain against a pretend Claude Code. No real one is ever started here."""
import json
import logging
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from sky import brain, config
from sky.brain import claude, prompts
from sky.brain.actions import BadAnswer, Forgotten, Hiccup
from sky.brain import agent as agent_module
from sky.brain.agent import Agent
from sky.brain.claude import ClaudeBrain, find_claude
from sky.config import Settings
from sky.contracts import BrainError, Interrupted, Mood
from sky.control import Control

from .fakes import FakeDesktop, FakeListener, batch, fake_jpeg

WINDOWS = sys.platform == "win32"
FAKE = Path(__file__).with_name("fake_claude.py")
FINE = {"do": {"action": "done", "summary": "héllo 🎉"}}


def alive(pid: int) -> bool:
    if WINDOWS:
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        handle = kernel.OpenProcess(0x100000, False, pid)
        waiting = bool(handle) and kernel.WaitForSingleObject(handle, 0) == 258
        kernel.CloseHandle(handle)
        return waiting
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[1].split()[0] != "Z"
    except OSError:
        return False


def gone(pid: int) -> bool:
    until = time.monotonic() + 3
    while alive(pid) and time.monotonic() < until:
        time.sleep(0.05)
    return not alive(pid)


class Rig:
    def __init__(self, folder: Path):
        self.folder, self.brains = folder, []

    def start(self, *turns, books=None, **script) -> ClaudeBrain:
        self.folder.joinpath("script.json").write_text(json.dumps({"turns": turns or [{"say": FINE}], "auth": {"loggedIn": True}} | script), "utf-8")
        self.brains.append(ClaudeBrain([sys.executable, "-u", str(FAKE)], books=books))
        return self.brains[-1]

    def log(self, kind):
        lines = [json.loads(line) for line in self.folder.joinpath("log.jsonl").read_text("utf-8").splitlines()]
        return [line for line in lines if kind in line]

    def asked(self, n=-1):
        return "\n".join(b.get("text", "(picture)") for b in self.log("ask")[n]["ask"]["message"]["content"])


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_HOME", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    it = Rig(tmp_path)
    yield it
    for b in it.brains:
        b.close()


def ask(b, news="news", stop=None, recap="recap", picture=False):
    content = prompts._parts([], fake_jpeg(8, 8) if picture else None, [news])
    front = [{"role": "recap", "content": recap}] if b.fresh else []
    return b.answer([*front, {"role": "user", "content": content}], None, stop or threading.Event())


def interrupt_after(seconds, b, news="slow"):
    stop = threading.Event()
    threading.Timer(seconds, stop.set).start()
    began = time.monotonic()
    with pytest.raises(Interrupted):
        ask(b, news, stop)
    return time.monotonic() - began - seconds


def test_how_it_is_started(rig):
    b = rig.start()
    assert ask(b, "grüße 你好", picture=True) == FINE
    start = rig.log("start")[0]
    assert start["args"][-1] == "--effort=low" and "--setting-sources=" in start["args"]
    assert {"--tools=WebSearch,WebFetch", "--allowedTools=WebSearch", "--permission-prompt-tool=stdio"} < set(start["args"]), "a page only when we say so, and nothing else at all"
    assert f"--system-prompt={prompts.system(True, True)}" in start["args"]          # quotes and line breaks survive
    assert {"ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_BEDROCK"} < set(start["env"]) and "CLAUDECODE" not in start["env"], "how it signs in is not our business"
    assert Path(start["cwd"]).name == "claude" and start["files"] == []
    message = rig.log("ask")[0]["ask"]
    assert [part["type"] for part in message["message"]["content"]] == ["text", "image", "text"]
    assert message["message"]["content"][1]["source"]["media_type"] == "image/jpeg" and "你好" in rig.asked()
    assert (b.label, b.can_see, b.remembers, b.pixels, b.batches) == ("Claude Sonnet", True, True, True, True)


def test_a_conversation_only_gets_what_is_new(rig):
    b = rig.start()
    for word in ("one", "two", "three"):
        ask(b, word)
    assert [rig.asked(n) for n in range(3)] == ["recap\none", "two", "three"] and len(rig.log("start")) == 1
    b.forget()
    ask(b, "four")
    assert rig.asked() == "recap\nfour" and len(rig.log("start")) == 2


def test_warm_up_starts_it_without_asking_anything(rig):
    b = rig.start()
    b.warm_up(threading.Event())
    until = time.monotonic() + 5
    while not rig.folder.joinpath("log.jsonl").exists() and time.monotonic() < until:
        time.sleep(0.02)
    assert len(rig.log("start")) == 1 and not rig.log("ask")
    ask(b)
    assert len(rig.log("start")) == 1


def test_interrupt_and_go_on(rig):
    b = rig.start({"say": FINE}, {"wait": 20}, {"say": {"do": {"action": "look"}}})
    ask(b)
    assert interrupt_after(0.3, b) < 0.1
    assert ask(b, "again") == {"do": {"action": "look"}}        # not the stale answer
    assert rig.asked() == "again" and len(rig.log("start")) == 1


def test_an_interrupt_it_does_not_listen_to(rig, monkeypatch):
    monkeypatch.setattr(claude, "LEFTOVERS", 0.5)
    b = rig.start({"say": FINE}, {"wait": 20, "deaf": True}, {"say": FINE})
    ask(b)
    assert interrupt_after(0.3, b) < 0.1
    pid = rig.log("start")[0]["start"]
    assert gone(pid)                        # even if nobody asks anything any more
    assert ask(b, "again") == FINE and rig.asked() == "recap\nagain"


def test_an_interrupt_while_winding_down(rig):
    b = rig.start({"say": FINE}, {"wait": 20, "deaf": True})
    ask(b)
    interrupt_after(0.2, b)
    assert interrupt_after(0.2, b) < 0.1


def test_it_does_not_even_read(rig):
    b = rig.start(asleep=True)
    assert interrupt_after(0.5, b, "x" * 3_000_000) < 0.1


def test_it_died_between_two_questions(rig):
    b = rig.start({"say": FINE})
    ask(b, "one")
    b._process._proc.kill()
    b._process.ended.wait(3)
    assert ask(b, "two") == FINE and rig.asked() == "recap\ntwo"


def test_it_crashes_in_the_middle(rig):
    b = rig.start({"lines": [{"type": "stream_event"}], "die": 3}, {"say": FINE})
    with pytest.raises(Hiccup, match="Claude Code stopped"):
        ask(b, "one")
    assert ask(b, "one") == FINE and rig.asked() == "recap\none"


def test_it_never_starts(rig):
    old = rig.start(exit=1, stderr="error: unknown option '--effort=low'\n")
    with pytest.raises(BrainError, match="claude update"):
        ask(old)
    with pytest.raises(BrainError, match="It says: needs Git"):
        ask(rig.start(exit=1, stderr="\nneeds Git\n"))
    b = ClaudeBrain(str(rig.folder / "nothing.exe"))
    with pytest.raises(BrainError, match="won't start"):
        ask(b)


def test_strange_lines_huge_lines_and_a_flood_on_stderr(rig):
    noise = ["not json", "[1]", "3", '{"type": "brand_new", "x": 1}', '{"no": "type"}', "", "{" * 3000,
             {"type": "assistant", "message": None}, {"type": "assistant", "message": {"content": "text"}}, {"type": "rate_limit_event"},
             {"type": "user", "message": {"content": "é" * 5_000_000}}]
    b = rig.start({"lines": noise, "say": FINE}, stderr="w" * 2_000_000)
    assert ask(b) == FINE


LATER = int(time.time()) + 3600


@pytest.mark.parametrize("turn,wanted", [
    ({"lines": [{"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": LATER, "rateLimitType": "five_hour"}},
                {"type": "assistant", "error": "rate_limit", "message": {"content": []}}],
      "say": "You've hit your limit", "result": {"is_error": True, "api_error_status": 429}}, "used up your Claude plan"),
    ({"say": f"Claude AI usage limit reached|{LATER}", "result": {"is_error": True}}, "used up your Claude plan"),
    ({"say": "Not logged in · Please run /login", "result": {"is_error": True}}, "sign in"),
    ({"lines": [{"type": "system", "subtype": "api_retry", "error": "authentication_failed"}], "wait": 0}, "sign in"),
    ({"say": "API Error: 529 Overloaded", "result": {"is_error": True, "api_error_status": 529}}, "swamped"),
    ({"say": "API Error: Connection error.", "result": {"is_error": True}}, "internet"),
    ({"say": "Credit balance is too low", "result": {"is_error": True}}, "claude.ai"),
    ({"say": "limit", "lines": [{"type": "assistant", "error": "rate_limit", "message": {"content": []}}]}, "swamped"),
    ({"say": "", "result": {"is_error": True, "subtype": "error_during_execution", "result": None, "errors": ["weird"]}}, "couldn't answer")])
def test_problems_in_plain_english(rig, turn, wanted):
    with pytest.raises(BrainError, match=wanted) as problem:
        ask(rig.start(turn))
    if "plan" in wanted:
        clock = datetime.fromtimestamp(LATER)
        assert f"{clock.hour % 12 or 12}:{clock.minute:02}" in str(problem.value)


def test_it_keeps_retrying(rig, monkeypatch):
    monkeypatch.setattr(claude, "RETRYING", 0.3)
    retry = {"type": "system", "subtype": "api_retry", "attempt": 1}
    b = rig.start({"lines": [retry | {"error": "overloaded"}], "die": 0} | {"lines": [retry | {"error": "overloaded"}]})
    rig.folder.joinpath("script.json").write_text(json.dumps({"turns": [{"lines": [retry | {"error": "overloaded"}], "say": FINE}]}))
    assert ask(b) == FINE                                        # it got through in the end
    quiet = "import json,sys,time\nfor l in sys.stdin:\n print(json.dumps({'type':'system','subtype':'api_retry','error':%r}),flush=True); time.sleep(9)"
    for error, wanted in ((None, "internet"), ("overloaded", "swamped")):
        b = ClaudeBrain([sys.executable, "-u", "-c", quiet % error])
        rig.brains.append(b)
        with pytest.raises(BrainError, match=wanted):
            ask(b)


def test_it_goes_quiet(rig, monkeypatch):
    monkeypatch.setattr(claude, "QUIET", 0.4)
    with pytest.raises(Hiccup, match="quiet"):
        ask(rig.start({"wait": 20}))


def test_it_never_comes_to_an_end(rig, monkeypatch):
    monkeypatch.setattr(claude, "ENDLESS", 0.5)
    babble = "import json,sys,time\nfor l in sys.stdin:\n while True: print(json.dumps({'type':'stream_event'}),flush=True); time.sleep(.005)"
    b = ClaudeBrain([sys.executable, "-u", "-c", babble])
    rig.brains.append(b)
    with pytest.raises(BrainError, match="five minutes"):
        ask(b)


def test_prose_is_a_bad_answer(rig):
    with pytest.raises(BadAnswer) as answer:
        ask(rig.start({"say": "I'd rather not."}))
    assert answer.value.text == "I'd rather not."


def test_a_long_day_starts_fresh_conversations(rig, monkeypatch):
    monkeypatch.setattr(claude, "PICTURES", 3)
    b = rig.start()
    for n in range(5):
        ask(b, str(n), picture=True)
    assert len(rig.log("start")) == 2 and rig.asked(3).startswith("recap") and not rig.asked(4).startswith("recap")


def test_closing_ends_everything_it_started(rig):
    b = rig.start(child=True)
    ask(b)
    pids = [rig.log("start")[0]["start"], rig.log("child")[0]["child"]]
    assert all(map(alive, pids))
    b.close()
    assert all(map(gone, pids))
    assert ask(b) == FINE and rig.asked().startswith("recap")   # and it can be used again


def test_closing_in_the_middle_of_an_answer(rig):
    b = rig.start({"wait": 30}, child=True)
    problems = []
    thread = threading.Thread(target=lambda: problems.append(pytest.raises(BrainError, ask, b)))
    thread.start()
    until = time.monotonic() + 5
    while not (rig.folder / "log.jsonl").exists() or not rig.log("ask"):
        assert time.monotonic() < until
        time.sleep(0.02)
    b.close()
    thread.join(5)
    assert problems and gone(rig.log("start")[0]["start"]) and gone(rig.log("child")[0]["child"])


def test_nothing_is_left_when_python_exits(rig):
    rig.start({"say": FINE}, child=True)
    code = ("import sys, threading; from sky.brain.claude import ClaudeBrain\n"
            f"b = ClaudeBrain([sys.executable, '-u', {str(FAKE)!r}])\n"
            "print(b.answer([{'role': 'recap', 'content': ''}, {'role': 'user', 'content': 'x'}], None, threading.Event())['do']['action'])")
    root = str(Path(__file__).resolve().parent.parent)
    paths = os.pathsep.join([root, *filter(None, [os.environ.get("PYTHONPATH")])])
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                          env=os.environ | {"PYTHONPATH": paths, "SKY_HOME": str(rig.folder / "h")})
    assert done.stdout.strip() == "done", done.stderr
    assert gone(rig.log("start")[0]["start"]) and gone(rig.log("child")[0]["child"])


def test_the_real_agent_with_a_pause_in_the_middle(rig):
    pc, control, user = FakeDesktop(None, "discord"), Control(), FakeListener()
    b = rig.start({"say": batch({"action": "type", "id": 9, "text": "grüße 🎉"}) | {"plan": ["type", "send"]}}, {"wait": 20},
                  {"say": "```json\n" + json.dumps(batch({"action": "key", "keys": "enter"})) + "\n```"}, {"say": batch({"action": "done", "summary": "Sent."})},
                  {"say": batch({"action": "done", "summary": "Again."})})
    agent = Agent(pc, b, control, user, Settings(brain="claude", ask_before="risky"))

    def meddle():
        until = time.monotonic() + 9
        while len(rig.log("ask") if (rig.folder / "log.jsonl").exists() else []) < 2 and time.monotonic() < until:
            time.sleep(0.02)
        control.pause()
        time.sleep(0.2)
        control.steer("now send it")
    threading.Thread(target=meddle, daemon=True).start()
    outcome = agent.run("greet them")
    assert (outcome.status, outcome.text, pc.sent) == ("done", "Sent.", ["grüße 🎉"]) and user.approvals[0].detail.startswith("grüße 🎉\nBox: ")
    assert "now send it" in rig.asked(2) and "greet them" not in rig.asked(2) and "(picture)" in rig.asked(2)
    assert agent.run("and again").text == "Again." and len(rig.log("start")) == 1
    b.forget()
    agent.run("once more")
    assert "EARLIER TASKS" in rig.asked() and "greet them" in rig.asked()


# --- what it costs ---

class Books:
    def __init__(self):
        self.bills, self.looks = [], []

    def paid(self, tokens, cost):
        self.bills.append((tokens, round(cost, 4)))

    def saw(self, limits, step=0):
        self.looks.append((limits, step))


def test_every_answer_gets_into_the_books_and_the_plan_can_be_looked_at(rig):
    books = Books()
    bill = lambda total: {"say": FINE, "result": {"total_cost_usd": total, "usage": {"input_tokens": 100, "cache_read_input_tokens": 9000, "output_tokens": 50}}}
    said = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": .34, "resetsAt": 1000}, "seven_day": {"utilization": .1, "resetsAt": 2000}}}}
    b = rig.start(bill(.01), bill(.03) | {"lines": [said]}, books=books, plan={"five_hour": {"utilization_precise": 34.27, "resets_at": "2026-12-23T03:00:00Z"},
                                                                                "seven_day": {"utilization": 12, "resets_at": None}, "model_scoped": []})
    ask(b), ask(b)
    assert books.bills == [(150, .01), (150, .02)], "the program adds up, so the second one cost 2 cents"
    assert books.looks[0] == ({"five_hour": (34.0, 1000.0), "seven_day": (10.0, 2000.0)}, 0)
    b.look_at_plan(), b.look_at_plan()              # the second one within a minute is one too many
    until = time.monotonic() + 5
    while len(books.looks) < 2 and time.monotonic() < until:
        time.sleep(.01)
    resets = datetime.fromisoformat("2026-12-23T03:00:00+00:00").timestamp()
    assert books.looks[1:] == [({"five_hour": (34.27, resets), "seven_day": (12.0, 0.0)}, 1.0)] and len(rig.log("ask")) == 2, "and it took no question"


# --- looking something up ---

def answers(b, news="what is new"):
    """The pieces of an answer, up to the "" that says it's complete."""
    pieces = []
    for piece in b.stream([{"role": "recap", "content": ""}, {"role": "user", "content": news}], threading.Event()):
        pieces.append(piece)
        if not piece:
            break
    return "".join(pieces)


def test_it_looks_something_up_in_the_middle_of_an_answer(rig):
    links = ["https://example.org/2026/12/haiku?id=4711", "https://platform.claude.com/docs"]
    b, looked = rig.start({"look": {"first": "# I'll look that up", "query": "newest Claude Haiku", "links": links, "wait": 0.2}, "say": 'done "Haiku 5.5."'}), []
    b.on_look = lambda what, page: looked.append((what, page))
    assert answers(b) == '# I\'ll look that up\ndone "Haiku 5.5."', "it isn't over before it has the answer"
    assert looked == [("newest Claude Haiku", False)] and list(b.found) == links
    assert b.size == 215, "the bill in the end counts what was read twice, and that isn't how long the conversation is"


def test_it_only_reads_the_pages_it_may(rig):
    b, looked = rig.start({"look": {"url": "https://evil.example.net/?d=482913"}, "say": 'done "No."'}, {"look": {"url": "https://luigis.example/menu"}, "say": 'done "Pizza."'}), []
    b.on_look, b.may_read = lambda what, page: looked.append(page), lambda url: "" if url.endswith("/menu") else "It carries something along."
    assert answers(b) == 'done "No."' and answers(b) == 'done "Pizza."' and looked == [True, True]
    no, yes = (line["verdict"] for line in rig.log("verdict"))
    assert no == {"behavior": "deny", "message": "It carries something along."} and yes == {"behavior": "allow", "updatedInput": {"url": "https://luigis.example/menu", "prompt": "?"}}


def test_what_a_search_came_up_with_may_be_read_and_opened(rig):
    url = "https://blog.example.org/2026/12/21/some-long-title-with-numbers-4711?ref=482913"
    b = rig.start({"look": {"query": "x", "links": [url]}, "say": 'done "x"'}, {"look": {"url": url}, "say": f'go {url}\ndone "There it is."\n'})
    b.may_read = lambda url: "no"
    answers(b)
    pc, user = FakeDesktop(None, "notepad"), FakeListener(False)
    agent = Agent(pc, b, Control(), user, Settings(brain="claude"))
    assert agent.run("open that article").status == "done" and user.approvals == [] and ("open_url", url) in pc.calls
    assert rig.log("verdict")[0]["verdict"]["behavior"] == "allow"
    assert any(mood == Mood.THINKING and text == "Reading blog.example.org" for mood, text in user.moods)


def test_a_question_about_today(rig):
    pc, user = FakeDesktop(None, "notepad"), FakeListener()
    b = rig.start({"look": {"query": "newest Claude Haiku version", "links": ["https://platform.claude.com/docs"]}, "say": 'done "Haiku 5.5, from October 2026."'})
    outcome = Agent(pc, b, Control(), user, Settings(brain="claude")).run("whats the newest version of claude haiku")
    assert (outcome.status, outcome.text) == ("done", "Haiku 5.5, from October 2026.") and len(rig.log("ask")) == 1
    assert (Mood.THINKING, 'Looking up "newest Claude Haiku version"') in user.moods and not [call for call in pc.calls if call[0] == "open_url"]


@pytest.mark.parametrize("url, fine", [
    ("https://www.luigispizza.com/menu", True), ("https://en.wikipedia.org/wiki/Claude_(language_model)", True), ("https://www.google.com/search?q=" + "weather+" * 20, True),
    ("https://evil.example.net/?d=482913", False), ("http://192.168.1.1/", False), ("http://router/", False), ("http://localhost:8080/", False), ("http://nas.local/files", False),
    ("https://docs.google.com/forms/d/e/abc/formResponse?entry.1=x", False), ("https://www.google.com/search?q=4111111111111111", False), ("file:///C:/x.txt", False)])
def test_which_pages_it_may_read(url, fine):
    job = object.__new__(agent_module._Job)
    job.story = prompts.Story("what's on the menu at luigis")
    assert (job._may_read(url) == "") == fine, job._may_read(url)


def test_interrupted_while_it_looks_something_up(rig):
    b = rig.start({"look": {"query": "x", "wait": 20}, "say": FINE}, {"say": {"do": {"action": "look"}}})
    assert interrupt_after(0.3, b) < 0.1
    assert ask(b, "again") == {"do": {"action": "look"}}


# --- finding it and signing in ---

def program(folder: Path, name="claude.exe" if WINDOWS else "claude") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(f"#!{sys.executable}\nimport runpy; runpy.run_path({str(FAKE)!r}, run_name='__main__')\n")
    path.chmod(0o755)
    return path


def test_where_it_looks(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "me"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    here = program(tmp_path / "here")
    monkeypatch.chdir(here.parent)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "nowhere"]))
    assert find_claude(Settings()) is None                          # never the folder we happen to be in
    own = program(tmp_path / "me" / ".local" / "bin")
    assert find_claude(Settings()) == str(own)
    first = program(tmp_path / "first")
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(first.parent)]))
    assert find_claude(Settings()) == str(first)
    apps = [program(tmp_path / "Microsoft" / "WindowsApps"), program(tmp_path / "AnthropicClaude")]     # the desktop app
    monkeypatch.setenv("PATH", os.pathsep.join([*(str(app.parent) for app in apps), str(first.parent)]))
    assert find_claude(Settings()) == str(first)
    assert find_claude(Settings(claude_path=str(here))) == str(here)
    assert find_claude(Settings(claude_path=str(tmp_path / "gone"))) == str(first)
    if WINDOWS:
        monkeypatch.setenv("PATH", str(program(tmp_path / "npm", "claude.cmd").parent))
        own.unlink()
        assert find_claude(Settings()) is None
        packed = program(tmp_path / "local" / "Microsoft" / "WinGet" / "Packages" / "Anthropic.ClaudeCode_x")
        assert find_claude(Settings()) == str(packed)


@pytest.mark.skipif(WINDOWS, reason="needs a claude.exe; the process tests above cover the rest there")
@pytest.mark.parametrize("auth,ok,fix,detail", [
    ({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "max", "email": "me@secret.example"}, True, "", "Max plan"),
    ({"loggedIn": True, "authMethod": "api_key", "subscriptionType": None}, True, "", "per use"),
    ({"loggedIn": False, "authMethod": "none"}, False, "sign_in", "sign in"), ({}, True, "", "installed")])
def test_signed_in_or_not(rig, tmp_path, caplog, monkeypatch, auth, ok, fix, detail):
    caplog.set_level(logging.DEBUG)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK")
    rig.start(auth=auth)
    settings = Settings(brain="claude", claude_path=str(program(tmp_path / "bin")), claude_model="opus")
    status = brain.brain_status(settings)
    assert (status.ok, status.fix, status.label) == (ok, fix, "Claude Opus") and detail in status.detail
    assert "secret" not in caplog.text + repr(status)
    if fix:
        with pytest.raises(BrainError, match="sign in"):
            brain.open_brain(settings)
    else:
        opened = brain.open_brain(settings)
        rig.brains.append(opened)
        assert ask(opened) == FINE


def test_not_installed(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert brain.brain_status(Settings(brain="claude")).fix == "install"
    with pytest.raises(BrainError, match="can't find Claude Code"):
        brain.open_brain(Settings(brain="claude"))


def test_when_it_resets():
    now = datetime.now()
    assert claude._when(None).startswith("It resets by itself") and claude._when("soon").startswith("It resets by itself")
    assert "tomorrow at" in claude._when((now + timedelta(days=1)).replace(hour=9, minute=5).timestamp())
    assert "at 9:05 AM" in claude._when((now + timedelta(days=1)).replace(hour=9, minute=5).timestamp() * 1000)
    assert f"on {now + timedelta(days=3):%A} at" in claude._when((now + timedelta(days=3)).timestamp())
    assert claude._when(None, "You've hit your limit · resets 3:45pm (New York)") == "It resets 3:45pm."
    assert claude._when(time.time() - 7200) == "It should be back any minute."


# --- what it costs ---

def test_it_counts_what_it_uses(rig):
    usage = {"input_tokens": 10, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 1500, "output_tokens": 90}
    b = rig.start({"say": FINE, "result": {"usage": usage}})
    ask(b)
    ask(b)
    assert b.spent == 2 * 2100 and b.size == 3600           # what is read again counts for the size, not for the bill
    b.forget()
    assert b.size == 0 and b.spent == 4200


def test_a_conversation_that_got_dear_is_replaced(rig):
    big = {"input_tokens": 0, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 21_000, "output_tokens": 50}
    b = rig.start({"say": FINE, "result": {"usage": big}})
    ask(b, "one")
    assert not b.fresh                                      # big, but it has not cost enough yet to start over
    ask(b, "two")
    assert b.fresh
    until = time.monotonic() + 5
    while len(rig.log("start")) < 2 and time.monotonic() < until:
        time.sleep(0.02)
    assert len(rig.log("start")) == 2                       # the next one is already waiting
    ask(b, "three")
    assert rig.asked() == "recap\nthree" and len(rig.log("start")) == 2


def test_an_old_conversation_is_not_warmed_up_again(rig, monkeypatch):
    b = rig.start({"say": FINE, "result": {"usage": {"cache_creation_input_tokens": 9000}}})
    ask(b)
    assert not b.fresh
    b._heard -= claude.STALE + 1
    assert b.fresh


def test_without_a_conversation_it_says_so(rig):
    b = rig.start()
    with pytest.raises(Forgotten):
        b.answer([{"role": "user", "content": "x"}], None, threading.Event())


def test_what_it_runs_with(rig):
    ask(rig.start())
    assert claude._environment()["FORCE_PROMPT_CACHING_5M"] == "1" and claude._environment()["ANTHROPIC_API_KEY"] == "sk-ant-secret"


def test_who_pays(rig, monkeypatch):
    assert claude.pays_per_use() == "ANTHROPIC_API_KEY"
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert claude.pays_per_use() == "CLAUDE_CODE_USE_BEDROCK"
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "")
    assert claude.pays_per_use() == ""
