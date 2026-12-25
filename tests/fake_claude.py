"""A pretend Claude Code for tests. Speaks the same lines, thinks nothing.

FAKE_CLAUDE_HOME is a folder with script.json in it:
  {"auth": {"loggedIn": true, ...}, "turns": [turn, turn, ...], "child": true, "stderr": "...", "exit": 1}
A turn is a dict; all keys are optional and used in this order:
  wait     seconds to think first (an interrupt cuts that short, unless "deaf" is true)
  lines    raw lines to print, as strings or objects
  die      exit with this code
  look     what it does on the web before that: {"first": "text it writes before", "query": "...", "links": [...], "wait": seconds}, or {"url": "..."}
  say      the answer, a string or an object. It comes in small pieces; "pace" is how many seconds each line of it takes
  result   extra fields for the result line
"plan" in the script is what it answers when somebody asks how full the plan is.
The last turn repeats. It goes on counting where it was after a restart, and writes what it saw to log.jsonl:
{"start": ...} once per process and {"ask": message} for every question.
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time

HOME = os.environ["FAKE_CLAUDE_HOME"]


def note(**what):
    with open(os.path.join(HOME, "log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(what) + "\n")


def out(line):
    data = line if isinstance(line, str) else json.dumps(line, ensure_ascii=False)
    sys.stdout.buffer.write(data.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def next_turn(turns):
    path = os.path.join(HOME, "count")
    count = int(open(path).read()) if os.path.exists(path) else 0
    with open(path, "w") as f:
        f.write(str(count + 1))
    return turns[min(count, len(turns) - 1)]


def main():
    with open(os.path.join(HOME, "script.json"), encoding="utf-8") as f:
        script = json.load(f)
    if sys.argv[1:3] == ["auth", "status"]:
        out(json.dumps(script["auth"], indent=2))
        return 0 if script["auth"].get("loggedIn") else 1
    if script.get("child"):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        note(child=child.pid)
    note(start=os.getpid(), args=sys.argv[1:], cwd=os.getcwd(), files=os.listdir("."),
         env=[k for k in os.environ if k.startswith(("ANTHROPIC", "CLAUDE"))])
    if script.get("stderr"):
        sys.stderr.write(script["stderr"])
        sys.stderr.flush()
    if "exit" in script:
        return script["exit"]
    if script.get("asleep"):
        time.sleep(30)

    questions, permits, stop = queue.Queue(), queue.Queue(), threading.Event()

    def listen():
        for raw in sys.stdin.buffer:
            message = json.loads(raw)
            if message["type"] == "user":
                questions.put(message)
            elif message["type"] == "control_response":
                permits.put(message["response"]["response"])
            elif message["request"]["subtype"] == "get_usage":
                out({"type": "control_response", "response": {"subtype": "success", "request_id": message["request_id"], "response": {"rate_limits": script.get("plan")}}})
            elif message["request"]["subtype"] == "interrupt":
                stop.set()
                out({"type": "control_response", "response": {"subtype": "success", "request_id": message["request_id"]}})
        questions.put(None)

    threading.Thread(target=listen, daemon=True).start()
    out({"type": "system", "subtype": "init", "tools": []})
    while (question := questions.get()) is not None:
        stop.clear()
        note(ask=question)
        turn = next_turn(script["turns"])
        until = time.monotonic() + turn.get("wait", 0)
        while time.monotonic() < until and (turn.get("deaf") or not stop.is_set()):
            time.sleep(0.01)
        for line in turn.get("lines", []):
            out(line)
        if "die" in turn:
            os._exit(turn["die"])
        if stop.is_set() and not turn.get("deaf"):
            out({"type": "assistant", "message": {"content": [{"type": "text", "text": '{"do": {"action": "stale"}}'}]}})
            out({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": None})
            continue
        say = turn.get("say", "")
        say = say if isinstance(say, str) else json.dumps(say, ensure_ascii=False)
        event = lambda **what: out({"type": "stream_event", "event": what})
        if look := turn.get("look"):
            page = "url" in look
            event(type="message_start", message={"role": "assistant", "content": [], "usage": {"input_tokens": 10, "cache_read_input_tokens": 100, "output_tokens": 1}})
            if first := look.get("first"):
                event(type="content_block_start", index=0, content_block={"type": "text", "text": ""})
                event(type="content_block_delta", index=0, delta={"type": "text_delta", "text": first})
                out({"type": "assistant", "message": {"content": [{"type": "text", "text": first}]}})
                event(type="content_block_stop", index=0)
            use = {"type": "tool_use", "id": "t1", "name": "WebFetch" if page else "WebSearch", "input": {"url": look["url"], "prompt": "?"} if page else {"query": look["query"]}}
            event(type="content_block_start", index=1, content_block=use | {"input": {}})
            out({"type": "assistant", "message": {"content": [use]}})
            event(type="content_block_stop", index=1)
            event(type="message_delta", delta={"stop_reason": "tool_use", "stop_sequence": None}, usage={"output_tokens": 20})
            event(type="message_stop")
            if page:
                out({"type": "control_request", "request_id": "r1", "request": {"subtype": "can_use_tool", "tool_name": "WebFetch", "input": use["input"], "tool_use_id": "t1"}})
                verdict = permits.get(timeout=5)
                note(verdict=verdict)
                found = verdict.get("message") or "The page."
            else:
                found = {"query": look["query"], "results": [{"tool_use_id": "s1", "content": [{"title": "x", "url": url} for url in look.get("links", [])]}, "Some text."]}
            stop.wait(look.get("wait", 0))
            out({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "..."}]}, "tool_use_result": found})
        event(type="message_start", message={"role": "assistant", "content": [], "usage": {"input_tokens": 10, "cache_read_input_tokens": 200, "output_tokens": 1}} if look else {})
        event(type="content_block_start", index=0, content_block={"type": "text", "text": ""})
        written = ""
        for piece in (part for line in say.splitlines(keepends=True) for part in (line[:7], line[7:]) if part):
            if turn.get("pace") and written.endswith("\n") and stop.wait(turn["pace"]):
                break
            written += piece
            event(type="content_block_delta", index=0, delta={"type": "text_delta", "text": piece})
        if stop.is_set() and not turn.get("deaf"):
            note(cut_short=written)
            out({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": None})
            continue
        event(type="content_block_stop", index=0)
        out({"type": "assistant", "message": {"content": [{"type": "text", "text": say}]}})
        event(type="message_delta", delta={"stop_reason": "end_turn", "stop_sequence": None}, usage={"output_tokens": 5})
        event(type="message_stop")
        out({"type": "result", "subtype": "success", "is_error": False, "result": say,
             "usage": {"input_tokens": 10, "output_tokens": 5}} | turn.get("result", {}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
