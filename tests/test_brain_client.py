"""The local brain against a pretend llama.cpp server."""
import json
import logging
import threading
import time

import pytest

from sky import brain
from sky.brain import client, prompts
from sky.brain.actions import BadAnswer, Hiccup, TooMuch, schema
from sky.brain.client import Brain, BrainInfo, find_brains, label_of, tidy
from sky.config import Settings
from sky.contracts import BrainError, Interrupted

from .fakes import FakeServer, do, fake_jpeg

SHAPE = schema()
NINE, BIG = "unsloth/Qwen3.5-9B-GGUF:Q4_K_M", "unsloth/Qwen4-35B-A3B-GGUF:IQ4_XS"


def ask(b, messages=None, stop=None, **more):
    return b.answer(messages or [{"role": "user", "content": "hi"}], SHAPE, stop or threading.Event(), **more)


def local(server, sees=True, key=""):
    return Brain(BrainInfo(server.url, "m", "M 9B", "Open WebUI", sees), key)


def picture_question():
    return [{"role": "system", "content": "s"}, {"role": "user", "content": prompts._parts(["before"], fake_jpeg(8, 8), ["after"])}]


@pytest.fixture
def places(monkeypatch):
    def use(*servers):
        monkeypatch.setattr(client, "PLACES", tuple((s.port, name) for s, name in servers))
    return use


# --- finding ---

def test_the_nine_wins_on_the_target_pc(places):
    entry = lambda id, **more: {"id": id, "status": {"value": "unloaded"}, "architecture": {"input_modalities": ["text", "image"]}} | more
    with FakeServer(models=[entry(BIG, status={"value": "loaded"}), entry(NINE), "nomic-embed-text", "whisper-large",
                            entry("half", status={"value": "downloading"})]) as s:
        places((s, "Open WebUI"))
        found = find_brains(Settings())
        assert [b.model for b in found] == [NINE, BIG]
        assert found[0] == BrainInfo(s.url, NINE, "Qwen3.5 9B", "Open WebUI", True, False) and found[1].loaded
        assert find_brains(Settings(brain_model=BIG))[0].model == BIG
        assert find_brains(Settings(brain_model="gone"))[0].model == NINE


def test_ranking():
    names = ["llama-3.1-8b", "qwen3.5-0.8b", "qwen3.5-27b", "qwen3.5-4b", "gemma-3-12b", "qwen3-vl-8b", "qwen4-9b"]
    infos = [BrainInfo("u", n, n, "s", client.sees(n), False) for n in names]
    assert [b.model for b in sorted(infos, key=client._rank)] == \
        ["qwen4-9b", "qwen3.5-4b", "qwen3-vl-8b", "gemma-3-12b", "qwen3.5-27b", "qwen3.5-0.8b", "llama-3.1-8b"]
    awake = [BrainInfo("u", "qwen4-9b", "", "s", True, False), BrainInfo("u", "gemma-3-12b", "", "s", True, True)]
    assert sorted(awake, key=client._rank)[0].model == "gemma-3-12b"


def test_a_web_page_on_the_port_is_not_a_brain(places):
    with FakeServer(page=True) as page, FakeServer(models=["qwen3.5:9b"]) as ollama:
        places((page, "llama.cpp"), (ollama, "Ollama"))
        assert [(b.label, b.server, b.can_see) for b in find_brains(Settings())] == [("Qwen3.5 9B", "Ollama", True)]


def test_nobody_home_is_quick(places, monkeypatch):
    with FakeServer() as slow:
        monkeypatch.setattr(slow, "page", property(lambda _: time.sleep(5)), raising=False)
        began = time.monotonic()
        monkeypatch.setattr(client, "PLACES", ((1, "a"), (slow.port, "b"), (9, "c")))
        find_brains(Settings())
        assert time.monotonic() - began < 2
    began = time.monotonic()
    assert find_brains(Settings(brain_url="http://127.0.0.1:1")) == [] and time.monotonic() - began < 2


def test_strange_lists_are_ignored():
    for listing in (None, [], {"data": "x"}, {"data": [None, 3, {}, {"id": 5}, {"id": ""}]}, {"data": [], "models": [None]}):
        assert client._models("u", "s", listing) == []
    single = {"data": [{"id": "C:\\x\\foo-7b.gguf", "owned_by": "llamacpp"}], "models": [{"model": "C:\\x\\foo-7b.gguf", "capabilities": ["multimodal"]}]}
    assert client._models("u", "s", single) == [BrainInfo("u", "C:\\x\\foo-7b.gguf", "Foo 7B", "s", True, True)]


def test_a_chosen_server_is_the_only_one_asked_and_the_user_knows_best():
    with FakeServer(models=["foo-7b"]) as s:
        chosen = Settings(brain_url=f"localhost:{s.port}", brain_model="my-model", brain_key="sk-1")
        assert [b.model for b in find_brains(chosen)] == ["my-model", "foo-7b"]
        assert s.headers[-1]["Authorization"] == "Bearer sk-1"


def test_a_key_never_goes_to_whatever_answers_on_a_local_port(places):
    with FakeServer() as s:
        places((s, "Open WebUI"))
        b = brain.open_brain(Settings(brain="local", brain_key="sk-secret"))
        ask(b)
        assert not any("Authorization" in h for h in s.headers)


def test_names_and_addresses():
    assert label_of("bartowski/Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf") == "Meta Llama 3.1 8B"
    assert tidy("http://LOCALHOST:1234/v1/chat/completions") == "http://127.0.0.1:1234/v1"
    assert tidy("example.com") == "https://example.com/v1" and tidy("http://a.b/v1beta/openai/") == "http://a.b/v1beta/openai"
    for bad in ("", "http://", "ftp://x", "a b", "http://x:99999", "http://[::1"):
        with pytest.raises(BrainError):
            tidy(bad)


def test_status_and_opening(places, monkeypatch):
    monkeypatch.setattr(client, "PLACES", ((1, "Open WebUI"),))
    status = brain.brain_status(Settings(brain="local"))
    assert (status.ok, status.fix) == (False, "start_server")
    with pytest.raises(BrainError, match="model server"):
        brain.open_brain(Settings(brain="local"))
    with FakeServer(models=[NINE]) as s:
        places((s, "Open WebUI"))
        assert brain.brain_status(Settings(brain="local")) == brain.BrainStatus(True, "Qwen3.5 9B", "On Open WebUI. It can see your screen.")


# --- asking ---

def test_what_goes_over_the_wire():
    with FakeServer([do("done", summary="héllo 🎉\u2028x")]) as s:
        assert ask(local(s))["do"]["summary"] == "héllo 🎉\u2028x"
        body = s.asked[0]
        assert body["response_format"]["json_schema"] == {"name": "answer", "strict": True, "schema": SHAPE}
        assert (body["stream"], body["temperature"], body["max_tokens"], body["cache_prompt"]) == (True, 0.2, 500, True)
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
    away = Brain(BrainInfo("https://api.example.com/v1", "m", "M", "api.example.com", True), "k")._body([], SHAPE, 5)
    assert "cache_prompt" not in away and "chat_template_kwargs" not in away


@pytest.mark.parametrize("reply", ['<think>{"do": 1} hmm</think>\n{"do": {"action": "x"}}', 'Sure!\n```json\n{"do": {"action": "x"}}\n```\nHope it helps {}',
    'so {this} it is</think>{"do": {"action": "x"}}', '{"thought": "a\nb", "do": {"action": "x"}} {"do": 2}', '{"action": "x"}'])
def test_the_answer_is_found_in_the_chatter(reply):
    with FakeServer([reply]) as s:
        found = ask(local(s))
        assert found.get("do", found) == {"action": "x"}


@pytest.mark.parametrize("reply", ["", "I would click it.", '{"do": {"action"', "<think>{\"do\": 1}", "[1, 2]", "{" * 5000])
def test_garbage_is_a_bad_answer(reply):
    with FakeServer([reply]) as s, pytest.raises(BadAnswer):
        ask(local(s))


def test_a_runaway_reply_is_cut_off():
    with FakeServer([json.dumps(do("look")) + " and so on" * 5000], token_delay=0.001) as s:
        began = time.monotonic()
        assert ask(local(s))["do"]["action"] == "look"
        assert time.monotonic() - began < 1 and s.hung_up.wait(5)


def test_a_server_that_does_not_stream():
    body = {"choices": [{"message": {"content": '{"do": {"action": "x"}}'}, "finish_reason": "stop"}]}
    with FakeServer([json.dumps(body).encode()]) as s:
        assert ask(local(s)) == {"do": {"action": "x"}}


def test_schema_refused_step_by_step_and_remembered():
    def refuse(body):
        kind = body.get("response_format", {}).get("type")
        return (400, "'response_format.type' is not supported") if kind else None
    with FakeServer(refuse=refuse) as s:
        b = local(s)
        ask(b), ask(b)
        assert [body.get("response_format", {}).get("type") for body in s.asked] == ["json_schema", "json_object", None, None]
        assert b.can_see


def test_pictures_refused_and_remembered():
    def refuse(body):
        return (500, "image input is not supported - hint: you may need to provide the mmproj") if "image_url" in json.dumps(body) else None
    with FakeServer(refuse=refuse) as s:
        b = local(s)
        ask(b, picture_question()), ask(b, picture_question())
        assert not b.can_see and len(s.asked) == 3
        assert s.asked[-1]["messages"][1]["content"] == "before\n\nafter" and "json_schema" in str(s.asked[-1])


def test_an_unclear_refusal_finds_the_culprit():
    with FakeServer(refuse=lambda body: (400, "Bad request") if "image_url" in json.dumps(body) else None) as s:
        b = local(s)
        ask(b, picture_question())
        assert not b.can_see and b._format == "json_schema"         # the format wasn't it
    with FakeServer(refuse=lambda body: (400, "Bad request")) as s:
        b = local(s)
        with pytest.raises(BrainError):
            ask(b, picture_question())
        assert b.can_see and b._format == "json_schema"             # nothing was, so nothing was learned


def test_newer_openai_models():
    def refuse(body):
        if "max_tokens" in body: return 400, "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."
        if "temperature" in body: return 400, "Unsupported value: 'temperature' does not support 0.2 with this model."
    with FakeServer(refuse=refuse) as s:
        ask(local(s))
        assert s.asked[-1]["max_completion_tokens"] == 500 and len(s.asked) == 3


def test_a_model_that_must_think_gets_more_room():
    def answers(body):
        thinking = {"choices": [{"delta": {"reasoning_content": "hm"}, "finish_reason": "length"}]}
        return json.dumps(thinking).encode() if body["max_tokens"] < 1000 else do("look")
    with FakeServer(answers) as s:
        assert ask(local(s))["do"]["action"] == "look" and s.asked[-1]["max_tokens"] == 3000


def test_loading_takes_a_while():
    left = [(503, "Loading model")] * 2
    with FakeServer(refuse=lambda body: left.pop() if left else None) as s:
        assert ask(local(s)) and len(s.asked) == 3


# --- interrupting ---

@pytest.mark.parametrize("when", ["before the first token", "in the middle"])
def test_stop_is_immediate_and_the_server_notices(when):
    first, between = (30, 0) if when.startswith("before") else (0, 0.2)
    with FakeServer(["{" + "x" * 5000], first_delay=first, token_delay=between) as s:
        stop = threading.Event()
        threading.Timer(0.4, stop.set).start()
        began = time.monotonic()
        with pytest.raises(Interrupted):
            ask(local(s), stop=stop)
        assert time.monotonic() - began < 0.4 + 0.15
        assert s.hung_up.wait(5)


def test_an_interrupt_that_is_already_there():
    with FakeServer(first_delay=5) as s:
        stop = threading.Event()
        stop.set()
        began = time.monotonic()
        with pytest.raises(Interrupted):
            ask(local(s), stop=stop)
        assert time.monotonic() - began < 0.1


# --- things that go wrong ---

def test_the_server_dies_halfway():
    with FakeServer([do("note", text="x" * 200)], die_after=5) as s, pytest.raises(Hiccup, match="Open WebUI"):
        ask(local(s))


def test_nobody_is_listening():
    with pytest.raises(BrainError, match="Is LM Studio open"):
        ask(Brain(BrainInfo("http://127.0.0.1:1/v1", "m", "M", "LM Studio", True)))
    with pytest.raises(BrainError, match="192.0.2.1"):
        raise client._unreachable("192.0.2.1")


def test_silence_times_out(monkeypatch):
    monkeypatch.setattr(client, "FIRST_TOKEN", 0.3)
    monkeypatch.setattr(client, "NEXT_TOKEN", 0.3)
    with FakeServer(first_delay=9) as s, pytest.raises(BrainError, match="three minutes"):
        ask(local(s))
    with FakeServer(["{" + "x" * 50], token_delay=2) as s, pytest.raises(BrainError):
        monkeypatch.setattr(client, "FIRST_TOKEN", 3)
        ask(local(s))


@pytest.mark.parametrize("status,said,wanted", [(401, "bad key sk-secret", "key"), (404, "model not found", "any more"), (400, "request exceeds the available context size", "bigger context"),
    (500, "failed to load model", "graphics card"), (500, "boom", "error 500")])
def test_complaints_in_plain_english_without_the_key(status, said, wanted, caplog):
    caplog.set_level(logging.DEBUG)
    with FakeServer(refuse=lambda body: (status, said)) as s, pytest.raises(BrainError, match=wanted) as problem:
        ask(local(s, key="sk-secret"))
    assert "sk-secret" not in str(problem.value) and "sk-secret" not in caplog.text
    assert isinstance(problem.value, TooMuch) == (wanted == "bigger context")


@pytest.mark.parametrize("key", ["sk-\nsecret", "ключ-secret", "sk secret"])
def test_a_broken_key_is_not_repeated(key):
    with pytest.raises(BrainError) as problem:
        Brain(BrainInfo("http://127.0.0.1:1/v1", "m", "M", "x", True), key)
    assert "secret" not in str(problem.value)
    with pytest.raises(BrainError, match="https"):
        Brain(BrainInfo("http://example.com/v1", "m", "M", "x", True), "sk-fine")


def test_warm_up_costs_one_token_and_swallows_everything():
    with FakeServer(["x"]) as s:
        local(s).warm_up(threading.Event())
        assert s.asked[0]["max_tokens"] == 1 and s.asked[0]["messages"][0]["content"] == prompts.system()
        assert "response_format" not in s.asked[0]
    Brain(BrainInfo("http://127.0.0.1:1/v1", "m", "M", "x", True)).warm_up(threading.Event())
    with FakeServer(refuse=lambda b: (400, "no")) as s:
        local(s).warm_up(threading.Event())
