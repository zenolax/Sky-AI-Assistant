"""Brains for people with an API key."""
import base64
import json
import threading
import time

import pytest

from .fakes import FakeDesktop, FakeListener, FakeServer, fake_jpeg
from sky import brain
from sky.brain import services
from sky.brain.actions import Forgotten
from sky.brain.agent import Agent
from sky.brain.client import BrainInfo, _models
from sky.brain.services import SERVICES, Talker, known, pick, service
from sky.config import Settings
from sky.contracts import BrainError, Interrupted
from sky.control import Control

TERRA = "gpt-6.1-terra"


def named(*models):
    return _models("https://x/v1", "x", {"data": [{"id": model} for model in models]})


@pytest.mark.parametrize("who, there, first", [
    ("openai", ["gpt-4o", "gpt-6-sol", "gpt-6.2-sol", "gpt-5.6-terra", "gpt-6.1-terra-2026-10-01", TERRA, "gpt-6-luna", "gpt-6.3-astra", "gpt-image-2.6-flare", "gpt-live-1.2", "text-embedding-3-large"], TERRA),
    ("openai", ["gpt-7-nova", "gpt-6.3-astra", "gpt-7-nova-mini", "gpt-7-mini", "gpt-5.4-mini"], "gpt-7-mini"),
    ("google", ["models/gemini-2.5-flash", "models/gemini-3.8-flash", "models/gemini-3.5-flash-lite", "models/gemini-4-argon", "models/gemini-3.10-flash", "models/gemini-embedding-001"], "models/gemini-3.10-flash"),
    ("openrouter", ["meta-llama/llama-4-scout", "openai/gpt-6.2-sol", "anthropic/claude-sonnet-5.6", "google/gemini-3.8-flash"], "google/gemini-3.8-flash"),
    ("xai", ["grok-4.7", "grok-4.20-0309-reasoning", "grok-4.6", "grok-imagine-image"], "grok-4.7"), ("mistral", ["open-mistral-nemo", "mistral-large-latest", "mistral-medium-latest", "mistral-ocr-4-0"], "mistral-medium-latest"),
    ("groq", ["whisper-large-v3", "llama-3.3-70b-versatile", "openai/gpt-oss-20b", "openai/gpt-oss-120b", "groq/compound"], "openai/gpt-oss-120b")])
def test_the_newest_of_the_right_size(who, there, first):
    found = pick(named(*there), service(who).wants)
    assert found[0].model == first and not {"text-embedding-3-large", "gpt-image-2.6-flare", "gpt-live-1.2", "whisper-large-v3", "mistral-ocr-4-0", "groq/compound"} & {b.model for b in found}


def test_what_the_models_are_called():
    assert [b.label for b in named("models/gemini-3.8-flash", "openai/gpt-oss-120b", TERRA, "grok-4.7")] == ["Gemini 3.8 Flash", "GPT OSS 120B", "GPT 6.1 Terra", "Grok 4.7"]
    assert [b.can_see for b in named("models/gemini-3.8-flash", "openai/gpt-oss-120b", TERRA, "grok-4.7", "mistral-medium-latest")] == [True, False, True, True, True]


# --- keys ---

def test_every_service_has_a_key_of_its_own():
    s = Settings(brain="key", brain_service="openai")
    s.brain_key = s.with_key(" sk-1 ")
    assert s.key == "sk-1"
    s.brain_service = "google"
    assert s.key == "", "Google never gets to see what belongs to OpenAI"
    s.brain_key = s.with_key("AIza2")
    s.brain, s.brain_url = "local", "192.168.1.5:3000"
    assert s.key == "" and s.with_key("") == s.brain_key
    s.brain, s.brain_service = "key", "openai"
    assert s.key == "sk-1"
    s.brain_key = s.with_key("")
    assert s.key == "" and json.loads(s.brain_key) == {"google": "AIza2"}


def test_a_key_from_before_there_were_several():
    s = Settings(brain="local", brain_url="http://192.168.1.5:3000/api", brain_key="sk-old")
    assert s.key == "sk-old" and Settings(brain="key", brain_url="192.168.1.5:3000", brain_key="sk-old").key == ""


def test_a_key_never_moves_to_another_server():
    s = Settings(brain="local", brain_url="http://192.168.1.5:3000")
    s.brain_key = s.with_key("sk-home")
    s.brain, s.brain_service = "key", "other"
    assert s.address == s.key == "", "the server at home is none of its business"
    s.service_url = "https://api.example.com/v1"
    s.brain_key = s.with_key("sk-paid")
    s.service_url = "https://evil.example.net/v1"
    assert s.key == ""
    s.service_url = "api.example.com"
    assert s.key == "sk-paid", "that's the same one"
    s.brain = "local"
    assert s.key == "sk-home" and s.address == "http://192.168.1.5:3000"
    s.brain_url = "http://localhost:3000"
    assert s.key == ""


def test_the_settings_are_taken_as_they_are_when_it_starts(monkeypatch):
    """Somebody changes the service while we are still asking the first one for its models."""
    from sky.brain import client
    s = Settings(brain="key", brain_service="openai")
    s.brain_key = s.with_key("sk-openai")
    s.brain_service = "google"
    s.brain_key = s.with_key("AIza")
    s.brain_service = "openai"

    def slow(settings):
        s.brain_service = "google"
        return named(TERRA), ""
    monkeypatch.setattr(client, "search", slow)
    assert brain.open_brain(s)._headers["Authorization"] == "Bearer sk-openai"


@pytest.mark.parametrize("settings, says", [({}, "I need a key from OpenAI for that."), ({"brain_service": "other"}, "I need an address and a key for that.")])
def test_without_a_key(settings, says):
    settings = Settings(brain="key", **settings)
    status = brain.brain_status(settings)
    assert (status.ok, status.detail, status.fix) == (False, says, "key")
    with pytest.raises(BrainError, match=says[:20]):
        brain.open_brain(settings)


@pytest.fixture
def openai(monkeypatch):
    """OpenAI, on this computer."""
    def serve(**how):
        server = FakeServer(**{"models": ("gpt-6-sol", TERRA)} | how)
        monkeypatch.setattr(services, "_BY_ID", {**services._BY_ID, "openai": SERVICES[0]._replace(url=server.url)})
        return server
    return serve


def test_opening_one(openai):
    settings = Settings(brain="key")
    settings.brain_key = settings.with_key("sk-1")
    with openai() as server:
        status = brain.brain_status(settings)
        assert (status.ok, status.label, status.detail) == (True, "GPT 6.1 Terra", "You pay OpenAI for what you use. A ChatGPT plan doesn't cover it.")
        opened = brain.open_brain(settings)
        assert isinstance(opened, Talker) and opened.label == "GPT 6.1 Terra" and opened.info.server == "OpenAI" and opened.can_see
        assert all(h["Authorization"] == "Bearer sk-1" for h in server.headers)
        server.headers.clear()
        settings.brain_model = "gpt-9-whatever"
        assert brain.open_brain(settings).label == "GPT 9 Whatever" and server.headers == [], "nobody has to ask for the list"
    assert known(Settings(brain="key", brain_service="other", brain_model="x")) is None


# --- the conversation ---

def talker(server, **about):
    return Talker(BrainInfo(server.url, TERRA, "GPT 6.1 Terra", "OpenAI", True), "sk-1")


def said(brain_, *messages, interrupted=None):
    return "".join(brain_.stream(list(messages), interrupted or threading.Event()))


RECAP = {"role": "recap", "content": ""}
def user(text): return {"role": "user", "content": text}


def test_it_remembers_and_only_hears_what_is_new():
    with FakeServer(answers=["open spotify\n", 'done "Here you go."']) as server:
        b = talker(server)
        assert b.fresh and (b.remembers, b.batches, b.streams, b.pixels) == (True, True, True, False)
        assert said(b, RECAP, user("play music")) == "open spotify\n" and not b.fresh
        assert said(b, user("Spotify is in front")) == 'done "Here you go."'
        first, second = server.asked
        assert [m["role"] for m in first["messages"]] == ["system", "user"] and first["reasoning_effort"] == "low" and "cache_prompt" not in first
        assert second["messages"][:2] == first["messages"], "or nothing of it would be cheap"
        assert [m["role"] for m in second["messages"]] == ["system", "user", "assistant", "user"] and second["messages"][2]["content"] == "open spotify\n"
        assert "x and y go from 0 to 1000" in first["messages"][0]["content"] and "WebSearch" not in first["messages"][0]["content"]
        assert (b.size, b.spent) == (4050, 500 + 50 + 2500 + 50)
        b.forget()
        assert b.fresh and b.size == 0
        with pytest.raises(Forgotten):
            said(b, user("and now?"))


def test_the_first_words_come_before_the_last():
    with FakeServer(answers=["open spotify\nwait 3\ndone \"ok\""], token_delay=.05) as server:
        b, began = talker(server), time.monotonic()
        stream = b.stream([RECAP, user("x")], threading.Event())
        assert next(stream) == "open spot" and time.monotonic() - began < .5
        stream.close()                          # enough heard
        assert server.hung_up.wait(5) and b._said[-1] == {"role": "assistant", "content": "open spot"}, "that is what it has said"


def test_stopping_in_the_middle():
    with FakeServer(answers=["open spotify"], first_delay=5) as server:
        b, stop = talker(server), threading.Event()
        threading.Timer(.15, stop.set).start()
        began = time.monotonic()
        with pytest.raises(Interrupted):
            said(b, RECAP, user("x"), interrupted=stop)
        assert time.monotonic() - began < 1 and server.hung_up.wait(5)
        server.first_delay = 0
        assert said(b, user("y")) and [m["content"] for m in server.asked[-1]["messages"][1:]] == ["x", "(no answer)", "y"], "it has been asked, so it knows"


def test_after_an_empty_answer_it_still_knows_the_question():
    with FakeServer(answers=["", "open spotify"]) as server:
        b = talker(server)
        assert said(b, RECAP, user("play some music")) == "" and said(b, user("There was no command in it.")) == "open spotify"
        assert "play some music" in str(server.asked[-1]["messages"])


def test_half_an_answer_never_starts_again(monkeypatch):
    """It types while the answer is still coming. A second try would type it twice."""
    from sky.brain import client
    tries = []

    async def stream(self, body, until, on_piece=None):
        tries.append(1)
        on_piece('type 4 "hello ')
        raise client._Rejected(503, "overloaded")
    monkeypatch.setattr(Talker, "_stream", stream)
    b = Talker(BrainInfo("https://api.example.com/v1", TERRA, "GPT", "OpenAI", True), "sk-1")
    heard = []
    with pytest.raises(BrainError):
        for piece in b.stream([RECAP, user("x")], threading.Event()):
            heard.append(piece)
    assert heard == ['type 4 "hello '] and len(tries) == 1


def test_a_busy_service_gets_a_few_tries(monkeypatch):
    from sky.brain import client
    monkeypatch.setattr(client, "BUSY", .5)
    with FakeServer(refuse=lambda body: (503, "overloaded")) as server:
        b = talker(server)
        b._local = False
        with pytest.raises(BrainError):
            said(b, RECAP, user("x"))
        assert len(server.asked) == 2


@pytest.mark.parametrize("status, body, wanted", [
    (401, {"error": {"message": "nope"}}, "OpenAI doesn't accept the key"), (400, {"code": "Client specified an invalid argument", "error": "Incorrect API key provided: xa***"}, "doesn't accept the key"),
    (400, [{"error": {"code": 400, "message": "Multiple authentication credentials received", "status": "INVALID_ARGUMENT"}}], "only answers with an error"),
    (400, [{"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}}], "doesn't accept the key"),
    (429, {"error": {"message": "You exceeded your current quota", "type": "insufficient_quota", "code": "insufficient_quota"}}, "no credit left"), (500, {}, "only answers with an error")])
def test_asking_for_the_models_with_a_bad_key(monkeypatch, status, body, wanted):
    import httpx
    from sky.brain import client
    answer = httpx.MockTransport(lambda request: httpx.Response(status, json=body))
    monkeypatch.setattr(client, "_client", lambda url, timeout: httpx.AsyncClient(transport=answer, timeout=timeout))
    settings = Settings(brain="key")
    settings.brain_key = settings.with_key("sk-1")
    said = brain.brain_status(settings).detail
    assert wanted.replace("OpenAI", "").strip() in said and "no model" not in said and "xa***" not in said


def test_the_word_for_programs_says_that_it_is_about_money():
    from sky.brain import client
    assert client._BROKE.search(client._complaint(b'{"error": {"message": "You exceeded your current quota, please check your plan.", "type": "insufficient_quota", "param": null, "code": "insufficient_quota"}}'))


def test_a_server_that_wants_nothing_extra():
    def refuse(body):
        return (400, "Extra inputs are not permitted: reasoning_effort") if "reasoning_effort" in body else (400, "Use 'max_completion_tokens' instead of max_tokens") if "max_tokens" in body else None
    with FakeServer(answers=["key a"], refuse=refuse) as server:
        b = talker(server)
        assert said(b, RECAP, user("x")) == "key a" and said(b, user("y")) == "key a" and len(server.asked) == 4, "it learns that once"
        assert server.asked[-1]["max_completion_tokens"] == services.ROOM


@pytest.mark.parametrize("status, says, wanted", [
    (429, '{"code": "insufficient_quota"} You exceeded your current quota', "OpenAI says that key has no credit left"), (402, "Insufficient credits", "OpenAI says that key has no credit left"),
    (401, "bad key", "OpenAI doesn't accept my key"), (404, "model not found", "OpenAI doesn't have GPT 6.1 Terra any more")])
def test_complaints_come_at_once_and_in_plain_words(status, says, wanted):
    with FakeServer(refuse=lambda body: (status, says)) as server:
        began = time.monotonic()
        with pytest.raises(BrainError, match=wanted):
            said(talker(server), RECAP, user("x"))
        assert time.monotonic() - began < 2


def test_old_pictures_go_once_there_are_many():
    def shown(n): return {"role": "user", "content": [{"type": "text", "text": f"step {n}"}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(fake_jpeg(10, 10)).decode()}}]}
    with FakeServer(answers=["key a"]) as server:
        b = talker(server)
        said(b, RECAP, shown(0))
        for n in range(1, 9):
            said(b, shown(n))
        counts = [json.dumps(asked).count('"image_url": {') for asked in server.asked]
        assert counts == [1, 2, 3, 4, 5, 6, 1, 2, 3] and "(an older picture)" in json.dumps(server.asked[-1])


def test_a_whole_task(monkeypatch, tmp_path):
    monkeypatch.setattr("sky.config.HOME", tmp_path)
    monkeypatch.setattr(Control, "sleep", lambda self, s: self.interrupted.wait(min(s, 0.02)) and self.check())
    with FakeServer(answers=['type 8 "buy milk"\nkey ctrl+s\n', 'type "todo" into "File name:" clear enter\n', 'done "Saved."']) as server:
        control = Control()
        pc = FakeDesktop(control)
        agent = Agent(pc, talker(server), control, FakeListener(), Settings(brain="key"))
        outcome = agent.run("write buy milk in a file called todo")
        assert (outcome.status, outcome.text) == ("done", "Saved.") and pc.files == {"todo.txt": "buy milk"} and outcome.tokens > 0
        assert agent.run("and now?").status == "done" and len(server.asked[-1]["messages"]) == 8, "the same conversation goes on"


def test_a_page_is_read_when_it_is_there(monkeypatch, tmp_path):
    monkeypatch.setattr("sky.config.HOME", tmp_path)
    monkeypatch.setattr(Control, "sleep", lambda self, s: self.interrupted.wait(min(s, 0.02)) and self.check())
    texts = ["", "Loading", "Rain until noon, then sun.", "Rain until noon, then sun."]
    with FakeServer(answers=["go https://weather.example\nread\n", 'done "Rain, then sun."']) as server:
        control = Control()
        pc = FakeDesktop(control)
        pc.read = lambda: texts.pop(0) if len(texts) > 1 else texts[0]
        assert Agent(pc, talker(server), control, FakeListener(), Settings(brain="key")).run("will it rain?").text == "Rain, then sun."
        assert "Rain until noon, then sun." in json.dumps(server.asked[-1])
