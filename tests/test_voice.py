"""Ears and mouth without a microphone, a speech model or Windows. The voices are synthetic, the speech detector is real."""
import hashlib
import http.server
import json
import math
import re
import sys
import threading
import time
import types
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("faster_whisper")
from sky.voice import ears  # noqa: E402
from sky.voice.ears import RATE, Ears, EarsError, clean  # noqa: E402


# --- sounds ---

def voice(seconds: float, level: float = -22, seed: int = 0) -> "np.ndarray":
    """Something the detector takes for a person: a buzzing throat behind three moving resonances, in syllables."""
    rng, n = np.random.default_rng(seed), int(seconds * RATE)
    t = np.arange(n) / RATE
    vowels = np.array([[730, 1090, 2440], [270, 2290, 3010], [300, 870, 2240], [530, 1840, 2480], [570, 840, 2410]])
    chosen = vowels[rng.integers(0, 5, int(seconds / 0.18) + 2)]
    syllable, inside = (t / 0.18).astype(int), t / 0.18 % 1
    blend = np.clip((inside - 0.3) / 0.4, 0, 1)[:, None]
    mouth = chosen[syllable] * (1 - blend) + chosen[syllable + 1] * blend
    throat = np.diff(np.floor(np.cumsum(115 * (1 + 0.12 * np.sin(4.4 * t))) / RATE), prepend=0) + rng.normal(0, 0.01, n)
    sound = np.zeros(n)
    for band, width, gain in ((0, 80, 1.0), (1, 100, 0.6), (2, 140, 0.35)):
        r, a, b, out = math.exp(-math.pi * width / RATE), 0.0, 0.0, np.empty(n)
        turns = 2 * r * np.cos(2 * np.pi * mouth[:, band] / RATE)
        for i in range(n):
            a, b = throat[i] * gain * (1 - r) + turns[i] * a - r * r * b, a
            out[i] = a
        sound += out
    sound *= np.clip(np.minimum(inside, 1 - inside) / 0.18, 0.05, 1)
    return (sound / np.sqrt(np.mean(sound ** 2)) * 10 ** (level / 20)).astype("float32")


def noise(seconds: float, level: float = -62, seed: int = 9) -> "np.ndarray":
    return np.random.default_rng(seed).normal(0, 10 ** (level / 20), int(seconds * RATE)).astype("float32")


# --- a pretend sound card ---

class PortAudioError(Exception):
    pass


class FakeSound(types.ModuleType):
    """sounddevice with one sound card, playing whatever a test puts in `sound`, faster than life unless told otherwise."""
    PortAudioError = PortAudioError

    def __init__(self, sound=None, speed=40.0):
        super().__init__("sounddevice")
        self.sound, self.speed = sound if sound is not None else noise(60), speed
        self.refuse = lambda way: None          # returns an exception for ways it doesn't like
        self.slow_open = 0.0
        self.then = "silence"                   # what happens after the sound: silence, unplugged or stuck
        self.hiccup: tuple[float, float] | None = None      # after so many seconds of sound, nothing at all for so long
        self.opened, self.live, self.restarts = [], 0, 0
        self.devices = [("Microphone (Blue Yeti)", 0, 2), ("Microphone (Blue Yeti)", 1, 2), ("Speakers", 1, 0),
                        ("Headset (WH-1000XM4)", 1, 1), ("Line In (Realtek)", 1, 2), ("Speakers [Loopback]", 1, 2)]
        self.default = types.SimpleNamespace(device=(0, 0))
        fake = self

        class InputStream:
            def __init__(self, callback, finished_callback, samplerate, channels, device, dtype, latency, extra_settings=None):
                way = {"samplerate": samplerate, "channels": channels, "device": device, "extra": extra_settings}
                fake.opened.append(way)
                time.sleep(fake.slow_open)
                if problem := fake.refuse(way):
                    raise problem
                self.samplerate, self.channels, self.callback, self.finished = float(samplerate), channels, callback, finished_callback
                self.stopping = threading.Event()
                fake.live += 1

            def start(self):
                self.thread = threading.Thread(target=self.play, daemon=True)
                self.thread.start()

            def play(self):
                step = int(self.samplerate / 100)
                sound = fake.sound
                if self.samplerate != RATE:
                    at = np.arange(int(len(sound) * self.samplerate / RATE)) * RATE / self.samplerate
                    sound = np.interp(at, np.arange(len(sound)), sound).astype("float32")
                at, began = 0, time.perf_counter()
                while not self.stopping.is_set():
                    if fake.hiccup and at >= fake.hiccup[0] * self.samplerate:
                        time.sleep(fake.hiccup[1])
                        began, fake.hiccup = began + fake.hiccup[1], None
                    block = sound[at:at + step]
                    if not len(block) and fake.then != "silence":
                        if fake.then == "unplugged":
                            self.finished()
                        return
                    block = np.pad(block, (0, step - len(block)))
                    self.callback(np.repeat(block[:, None], self.channels, axis=1), step, None, None)
                    at += step
                    time.sleep(max(at / self.samplerate / fake.speed - (time.perf_counter() - began), 0))

            def abort(self):
                self.stopping.set()

            def close(self):
                if not self.stopping.is_set() or getattr(self, "thread", None):
                    self.stopping.set()
                fake.live -= 1

        self.InputStream = InputStream

    def WasapiSettings(self, auto_convert):
        return "convert"

    def query_hostapis(self):
        return [{"name": "MME", "devices": [0], "default_input_device": 0},
                {"name": "Windows WASAPI", "devices": [i for i, d in enumerate(self.devices) if d[1] == 1], "default_input_device": 3}]

    def query_devices(self, index=None):
        facts = [{"name": name, "index": i, "hostapi": host, "max_input_channels": channels, "default_samplerate": 48000.0}
                 for i, (name, host, channels) in enumerate(self.devices)]
        return facts if index is None else facts[index]

    def _terminate(self):
        self.restarts += 1

    def _initialize(self):
        pass


class FakeWhisper:
    def __init__(self, text=" Open the settings.", **facts):
        self.text, self.facts, self.heard, self.slow = text, facts, [], 0.0

    def transcribe(self, sound, **options):
        self.heard.append(sound)
        assert options["condition_on_previous_text"] is False
        time.sleep(self.slow)
        facts = {"no_speech_prob": 0.02, "avg_logprob": -0.2, "compression_ratio": 1.0} | self.facts
        return iter([types.SimpleNamespace(text=self.text, **facts)]), None


@pytest.fixture
def ear(monkeypatch, tmp_path):
    """An Ears with a pretend sound card (`ear.card`) and a pretend speech model (`ear.model_in_use`)."""
    card = FakeSound()
    monkeypatch.setitem(sys.modules, "sounddevice", card)
    monkeypatch.setattr(ears, "_AUDIO", ears._Audio())
    monkeypatch.setattr(ears, "_plugged_in", lambda: [d[0] for d in card.devices])
    monkeypatch.setattr(ears.importlib.util, "find_spec", lambda name: True)
    made = Ears(folder=tmp_path)
    made.card, made._whisper = card, FakeWhisper()
    made._load_detector()
    made.levels = []
    made.hear = lambda cancel=None, **more: made.listen(made.levels.append, cancel or threading.Event(), **more)
    yield made
    ears._AUDIO.worker.do(lambda: None).result(5)
    assert card.live == 0, "the microphone was left open"


# --- listening ---

def test_it_hears_a_sentence_and_stops_after_it(ear):
    ear.card.sound = np.concatenate([noise(1.0), voice(2.0), noise(20)])
    assert ear.hear() == "Open the settings."
    seconds = len(ear._whisper.heard[0]) / RATE
    assert 2.0 < seconds < 3.0, "only the talking goes to the model, with a little room around it"
    assert 110 < len(ear.levels) < 150, "it stopped about a second after the last word"
    assert ear.card.opened[0] == {"samplerate": RATE, "channels": 1, "device": 3, "extra": "convert"}


def test_the_level_is_lively_for_a_voice_and_still_in_a_quiet_room(ear):
    ear.card.sound = np.concatenate([noise(1.5), voice(2.0), noise(20)])
    ear.hear()
    before, during = ear.levels[:40], ear.levels[50:105]
    assert max(before) == 0 and ear.levels[-1] == 0
    assert max(during) > 0.85 and np.std(during) > 0.1 and 0.35 < np.mean(during) < 0.95


@pytest.mark.parametrize("room, person", [(-62, -45), (-38, -20), (-75, -14)])
def test_the_level_copes_with_timid_microphones_and_loud_fans(room, person):
    meter = ears._Meter()
    sound = np.concatenate([noise(2.0, room), voice(3.0, person) + noise(3.0, room), noise(4.0, room)])
    levels = [meter.feed(sound[i:i + 512]) for i in range(0, len(sound) - 511, 512)]
    assert max(levels[:60]) == 0 and max(levels[-60:]) == 0
    assert np.percentile(levels[63:155], 90) > 0.6


def test_a_quiet_room_gives_up_after_six_seconds(ear):
    assert ear.hear() == ""
    assert max(ear.levels) == 0 and 180 < len(ear.levels) < 200 and not ear._whisper.heard


def test_a_noisy_room_with_clicks_is_not_speech_either(ear):
    rng = np.random.default_rng(3)
    ear.card.sound = noise(20, -35) + ((rng.random(20 * RATE) < 0.0005) * rng.normal(0, 0.4, 20 * RATE)).astype("float32")
    assert ear.hear() == "" and not ear._whisper.heard


def test_it_stops_with_a_fan_running_and_the_tv_on(ear):
    ear.card.sound = np.concatenate([noise(1, -42), voice(2.0, -18) + noise(2.0, -42), voice(12, -46, seed=4) + noise(12, -42)])
    assert ear.hear() == "Open the settings."
    assert len(ear.levels) < 170


def test_a_pause_to_think_does_not_cut_you_off(ear):
    ear.card.sound = np.concatenate([noise(0.5), voice(1.2), noise(0.7), voice(1.0, seed=2), noise(20)])
    ear.hear()
    assert len(ear._whisper.heard[-1]) / RATE > 2.9


def test_an_unfinished_sentence_gets_more_time(ear):
    """After "open the" one may think for a whole second; after "open the settings" there is nothing to wait for."""
    ear.card.sound = np.concatenate([noise(0.5), voice(1.2), noise(1.2), voice(1.0, seed=2), noise(20)])
    ear.hear()
    assert len(ear._whisper.heard[-1]) / RATE < 2.2
    ear.levels.clear()
    ear._whisper.text = " Open the"
    ear.hear()
    assert len(ear._whisper.heard[-1]) / RATE > 3.3 and len(ear.levels) < 180


def test_it_works_out_the_words_before_it_is_sure_that_you_are_done(ear):
    """By the time the pause is long enough, the words are there already, even when that took a while."""
    ear.card.speed, ear._whisper.slow = 4, 0.05         # 0.2 s of this sound
    ear.card.sound = np.concatenate([noise(0.5), voice(1.5), noise(20)])
    assert ear.hear() == "Open the settings."
    assert (len(ear.levels) - 1) * 0.032 < 2.0 + 0.95


def test_two_can_share_a_microphone_and_the_second_can_start_in_the_past(ear):
    """While one waits for our name, the other gets what was said since then, and nothing is opened twice."""
    ear.card.speed, ear.card.sound = 4, np.concatenate([noise(0.3), voice(1.5), noise(20)])
    first = ears._Take()
    ears._AUDIO.worker.do(lambda: ears._AUDIO.open("", first)).result(5)
    time.sleep(1.4 / 4)
    assert ear.hear(since=RATE // 10) == "Open the settings." and len(ear.card.opened) == 1
    assert len(ear._whisper.heard[0]) / RATE > 1.6 and 2.4 * RATE < ear.place < 3.2 * RATE
    ears._AUDIO.worker.do(lambda: ears._AUDIO.close(first)).result(5)
    assert ear.card.live == 0


def test_a_cough_is_not_a_task(ear):
    ear.card.sound = np.concatenate([noise(1), voice(0.09), noise(20)])
    assert ear.hear() == "" and not ear._whisper.heard


def test_a_short_yes_is_enough(ear):
    ear.card.sound, ear._whisper.text = np.concatenate([noise(1), voice(0.35), noise(20)]), " Yes."
    assert ear.hear() == "Yes."


def test_it_does_not_listen_forever(ear):
    ear.card.sound = voice(12)
    assert ear.hear(max_seconds=4) == "Open the settings."
    assert len(ear.levels) == 126


@pytest.mark.parametrize("when", [0.0, 0.2])
def test_cancel_is_instant_while_recording(ear, when):
    ear.card.speed, ear.card.sound = 1, voice(5)
    assert cancel_after(ear, when) < 0.1


def test_cancel_is_instant_while_a_headset_wakes_up(ear):
    ear.card.slow_open = 1.0
    assert cancel_after(ear, 0.2) < 0.1 and ear.levels == [0.0]


def test_cancel_is_instant_while_transcribing(ear):
    ear.card.sound, ear._whisper.slow = np.concatenate([voice(1.0), noise(9)]), 1.0
    assert cancel_after(ear, 0.5) < 0.1 and ear._whisper.heard


def cancel_after(ear, seconds: float) -> float:
    cancel, moment = threading.Event(), []
    threading.Timer(seconds, lambda: (moment.append(time.perf_counter()), cancel.set())).start()
    assert ear.hear(cancel) == ""
    return time.perf_counter() - moment[0]


def test_the_model_may_still_be_loading(ear, monkeypatch):
    whisper, ear._whisper, ear._detector = ear._whisper, None, None
    monkeypatch.setattr(ear, "installed", lambda: True)
    monkeypatch.setattr(ear, "_load", lambda: (time.sleep(0.6), ear._load_detector(), setattr(ear, "_whisper", whisper)))
    ear.card.sound = np.concatenate([noise(0.5), voice(1.0), noise(20)])
    assert ear.hear() == "Open the settings."


def test_without_the_speech_detector_loudness_will_do(ear):
    ear._detector = ears._Loudness
    ear.card.sound = np.concatenate([noise(1.0), voice(2.0), noise(20)])
    assert ear.hear() == "Open the settings." and len(ear.levels) < 150


# --- microphones that misbehave ---

def test_a_microphone_that_only_does_44100_in_stereo(ear):
    ear.card.refuse = lambda way: None if (way["samplerate"], way["channels"]) == (48000, 1) else PortAudioError("no", -9997)
    ear.card.sound = np.concatenate([noise(1.0), voice(2.0), noise(20)])
    assert ear.hear() == "Open the settings."
    assert 2.0 < len(ear._whisper.heard[0]) / RATE < 3.0


@pytest.mark.parametrize("then", ["unplugged", "stuck"])
def test_unplugged_in_the_middle_of_a_sentence(ear, then):
    ear.card.sound, ear.card.then = voice(1.0), then
    with pytest.raises(EarsError, match="Plug it back in"):
        ear.hear()


def test_the_chosen_microphone_is_used_or_missed_by_name(ear):
    ear.microphone = "Line In (Realtek)"
    ear.hear()
    assert ear.card.opened[-1]["device"] == 4
    ear.microphone = "Fancy Mic"
    with pytest.raises(EarsError, match="“Fancy Mic”.*Plug it in"):
        ear.hear()


def test_microphones_have_the_names_people_know(ear):
    for _ in range(2):
        assert ear.microphones() == ["Headset (WH-1000XM4)", "Microphone (Blue Yeti)", "Line In (Realtek)"] and not ear.card.restarts
    ear.card.devices[3] = ("Gone", 1, 0)
    assert ear.microphones() == ["Microphone (Blue Yeti)", "Line In (Realtek)"] and ear.card.restarts


def test_no_microphone_at_all(ear):
    ear.card.devices = [("Speakers", 1, 0)]
    ear.card.query_hostapis = lambda: [{"name": "Windows WASAPI", "devices": [0], "default_input_device": -1}]
    assert ear.microphones() == []
    with pytest.raises(EarsError, match="can't find a microphone"):
        ear.hear()


def test_the_checkup_listens_for_a_moment(ear):
    ear.card.sound = noise(3, -50)
    assert -52 < ear.loudest(threading.Event()) < -47
    ear.card.sound = np.zeros(3 * RATE, "float32")
    assert ear.loudest(threading.Event()) == ears.QUIET
    ear.card.refuse = lambda way: PortAudioError("no", -9997)
    with pytest.raises(EarsError, match="won't start"):
        ear.loudest(threading.Event())


@pytest.mark.parametrize("code, words", [(-2147024891, "microphone privacy"), (0x8889000A - 2 ** 32, "to itself"),
                                         (0x88890010 - 2 ** 32, "sound service"), (1, "won't start")])
def test_windows_says_no(ear, code, words):
    ear.card.refuse = lambda way: PortAudioError("Unanticipated host error", -9999, (1, code, ""))
    with pytest.raises(EarsError, match=words):
        ear.hear()


def test_blocked_by_silence(ear, monkeypatch):
    monkeypatch.setattr(ears, "_blocked_by_windows", lambda: True)
    ear.card.sound = np.zeros(RATE, "float32")
    with pytest.raises(EarsError, match="microphone privacy"):
        ear.hear()


def test_a_missing_package_only_turns_voice_off(monkeypatch, tmp_path):
    monkeypatch.setattr(ears.importlib.util, "find_spec", lambda name: name != "sounddevice")
    broken = Ears(folder=tmp_path)
    assert "sounddevice is missing" in broken.trouble
    with pytest.raises(EarsError, match="Voice is off"):
        broken.listen(print, threading.Event())


def test_no_model_no_listening(ear):
    ear._whisper = None
    with pytest.raises(EarsError, match="Turn on voice in Settings"):
        ear.hear()
    with pytest.raises(EarsError, match="Turn on voice in Settings"):
        ear.load()
    assert not ear.card.opened


# --- what Whisper makes up ---

@pytest.mark.parametrize("text", ["Thanks for watching!", " Thank you for watching.", "you", " You.", "[Music]", "(upbeat music) ♪♪",
                                  "Subtitles by the Amara.org community", "Please subscribe to my channel.", "no no no no no", " ...", "Uh.",
                                  "Thank you so much for watching!", "See you in the next video.", "Transcribed by https://otter.ai", "*sighs*"])
def test_inventions_are_dropped(text):
    assert clean(text) == ""


@pytest.mark.parametrize("text", ["Open Discord.", "Yes.", "Stop.", "Thank Sam for the photos.", "Subscribe Dad to the newsletter.",
                                  "No, no, the other one.", "Tell her I'll see you next week.", "Watch it for me.", "Ü ber cool?"])
def test_real_sentences_stay(text):
    assert clean(f"  {text} ") == text


def test_mumbling_never_becomes_a_yes(ear):
    ear.card.sound = np.concatenate([voice(0.4), noise(20)])
    ear._whisper.text, ear._whisper.facts = " Yeah.", {"no_speech_prob": 0.5}
    assert ear.hear() == ""
    ear._whisper.facts = {"no_speech_prob": 0.8, "avg_logprob": -0.9}
    ear._whisper.text = " Delete everything on the desktop."
    assert ear.hear() == ""


# --- the download ---

FILES = {"config.json": b"{}", "tokenizer.json": b'{"a": 1}' * 40, "vocabulary.txt": b"word\n" * 99, "model.bin": bytes(range(256)) * 8000,
         "README.md": b"not needed"}


class Hub:
    """A little Hugging Face that can be told to misbehave."""

    def __init__(self):
        self.files, self.asked, self.cut_after, self.status, self.ranges, self.slow, self.page = dict(FILES), [], 0, 0, True, 0, b""
        hub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                hub.asked.append((self.path, self.headers.get("Range")))
                if hub.status:
                    return self.send(hub.status, b"")
                if hub.page:
                    return self.send(200, hub.page)
                if self.path.startswith("/api/models/Systran/faster-whisper-small.en/revision/main?"):
                    listing = [{"rfilename": n, "size": len(d), "blobId": hashlib.sha1(b"blob %d\0" % len(d) + d).hexdigest()} for n, d in FILES.items()]
                    listing[3]["lfs"] = {"sha256": hashlib.sha256(FILES["model.bin"]).hexdigest(), "size": len(FILES["model.bin"]), "pointerSize": 134}
                    return self.send(200, json.dumps({"sha": "abc123", "siblings": listing}).encode())
                assert self.path.startswith("/Systran/faster-whisper-small.en/resolve/abc123/")
                data, start = hub.files[self.path.rsplit("/", 1)[1]], 0
                if self.headers.get("Range") and hub.ranges:
                    start = int(self.headers["Range"].removeprefix("bytes=").rstrip("-"))
                self.send(206 if start else 200, data[start:])

            def send(self, status, body):
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    for at in range(0, len(body), 50_000):
                        if hub.cut_after and at >= hub.cut_after:
                            self.close_connection = True
                            return
                        self.wfile.write(body[at:at + 50_000])
                        time.sleep(hub.slow)
                except OSError:
                    self.close_connection = True

            def log_message(self, *_):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def hub(monkeypatch):
    made = Hub()
    monkeypatch.setenv("HF_ENDPOINT", f"http://127.0.0.1:{made.server.server_port}/")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield made
    made.server.shutdown()


def test_download_with_progress(hub, tmp_path):
    e, seen = Ears(folder=tmp_path), []
    assert not e.installed() and e.download_size() == "about 480 MB"
    e.download(seen.append, threading.Event())
    assert e.installed()
    assert seen == sorted(seen) and seen[-1] == 1.0 and len(seen) > 8 and all(0 <= p <= 1 for p in seen)
    assert {p.name: p.read_bytes() for p in (tmp_path / "small.en").iterdir()} == {n: d for n, d in FILES.items() if n != "README.md"}
    asked = len(hub.asked)
    e.download(seen.append, threading.Event())
    assert len(hub.asked) == asked + 1, "what's there isn't fetched again"


def test_cancelled_downloads_stop_at_once_and_carry_on_later(hub, tmp_path):
    e, cancel, seen = Ears(folder=tmp_path), threading.Event(), []
    hub.slow = 0.05
    moment = []
    threading.Timer(0.5, lambda: (moment.append(time.perf_counter()), cancel.set())).start()
    e.download(seen.append, cancel)
    assert time.perf_counter() - moment[0] < 0.1 and not e.installed() and 0 < seen[-1] < 1
    hub.slow = 0
    again = []
    e.download(again.append, threading.Event())
    assert e.installed() and again[0] >= seen[-1] and hub.asked[-1][1].startswith("bytes=")
    assert (tmp_path / "small.en/model.bin").read_bytes() == FILES["model.bin"]


def test_a_wobbly_connection_is_ridden_out(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(ears._Download, "_fetch", patched_waits(ears._Download._fetch))
    hub.cut_after = 700_000
    e = Ears(folder=tmp_path)
    e.download(lambda p: None, threading.Event())
    assert e.installed() and (tmp_path / "small.en/model.bin").read_bytes() == FILES["model.bin"]


def patched_waits(fetch):
    def quick(self, web, file):
        waiting = self._unwanted.wait
        self._unwanted.wait = lambda seconds=None: waiting(0.01)
        return fetch(self, web, file)
    return quick


def test_a_server_that_cannot_continue_starts_over(hub, tmp_path):
    (tmp_path / "small.en").mkdir()
    (tmp_path / "small.en/model.bin.part").write_bytes(b"something else" * 100)
    hub.ranges = False
    e = Ears(folder=tmp_path)
    e.download(lambda p: None, threading.Event())
    assert (tmp_path / "small.en/model.bin").read_bytes() == FILES["model.bin"]


@pytest.mark.parametrize("trouble, words", [({"status": 404}, "Choose another"), ({"status": 503}, "error 503.*few minutes"),
                                            ({"page": b"<html>Hotel Wi-Fi</html>"}, "sign-in page"),
                                            ({"files": FILES | {"model.bin": bytes(len(FILES["model.bin"]))}}, "damaged on the way")])
def test_downloads_fail_in_plain_words(hub, tmp_path, trouble, words):
    for name, value in trouble.items():
        setattr(hub, name, value)
    e = Ears(folder=tmp_path)
    with pytest.raises(EarsError, match=words):
        e.download(lambda p: None, threading.Event())
    assert not e.installed() and not (tmp_path / "small.en/model.bin.part").exists()


def test_offline(monkeypatch, tmp_path):
    monkeypatch.setenv("HF_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with pytest.raises(EarsError, match="Check your internet connection"):
        Ears(folder=tmp_path).download(lambda p: None, threading.Event())


def test_a_full_drive(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(ears.shutil, "disk_usage", lambda path: types.SimpleNamespace(free=1000))
    with pytest.raises(EarsError, match="drive is full.*480 MB"):
        Ears(folder=tmp_path).download(lambda p: None, threading.Event())


def test_an_unknown_model_becomes_the_usual_one(tmp_path):
    assert Ears("gigantic.xx", folder=tmp_path).model == "small.en" and Ears("medium.en").download_size() == "about 1.5 GB"


# --- the mouth ---

from sky.voice import mouth as mouth_module  # noqa: E402
from sky.voice.mouth import Mouth, speakable  # noqa: E402


@pytest.mark.parametrize("text, spoken", [
    ("**Done!** I sent it to *Sam* 🎉", "Done! I sent it to Sam."),
    ("# Results\n- one\n- `two`\n\n---\nSee [the page](https://a.b/c?d=e).", "Results. one. two. See the page."),
    ("I opened https://www.youtube.com/watch?v=abc, then stopped.", "I opened youtube.com, then stopped."),
    ("Look at https://example.com/a_b_c.", "Look at example.com."),
    ("my_file_name.txt is 5 * 3 = 15 👍🏽", "my_file_name.txt is 5 * 3 = 15."),
    ("Name | Size\n--- | ---\ncat | 5", "Name, Size. cat, 5."),
    ("```python\nprint(1)\n```", ""), ("🎉🎉", ""), ("", ""), ("It's 20°C <b>outside</b>", "It's 20°C outside."),
    ("C:\\Users\\Sam is <3 GB", "C:\\Users\\Sam is <3 GB.")])
def test_only_words_are_spoken(text, spoken):
    assert speakable(text) == spoken


class FakeSpeaker:
    def __init__(self):
        self.said, self.Voice, self.until, self.thread, self.broken = [], None, 0.0, set(), False

    def Speak(self, text, flags):
        assert flags == 19
        self.thread.add(threading.current_thread().name)
        if self.broken:
            raise OSError("no loudspeaker")
        self.said.append(text)
        self.until = time.monotonic() + (0.3 if text else 0)

    def WaitUntilDone(self, _milliseconds):
        return time.monotonic() >= self.until


VOICES = [("Microsoft David - English (United States)", "Male", "409"), ("Microsoft Hazel - English (Great Britain)", "Female", "809"),
          ("Microsoft Aria - English (United States)", "Female", "409;9"), ("Microsoft Zira - English (United States)", "Female", "409")]


@pytest.fixture
def speaker(monkeypatch):
    made = FakeSpeaker()
    made.voices, made.left = [mouth_module._Voice(n, n, g, l) for n, g, l in VOICES], []
    monkeypatch.setattr(mouth_module, "_enter_com", lambda: lambda: made.left.append(True))
    monkeypatch.setattr(mouth_module, "_connect", lambda: (made, made.voices))
    return made


def until(condition, seconds=2.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    return condition()


def test_talking_and_hushing(speaker):
    m, heard = Mouth(), []
    started = time.perf_counter()
    m.say("One.", then=lambda: heard.append(1)), m.say("*Two*", then=lambda: heard.append(2))
    assert time.perf_counter() - started < 0.05 and m.speaking
    assert until(lambda: speaker.said[-1:] == ["Two."]) and speaker.Voice == VOICES[3][0]
    assert until(lambda: not m.speaking) and until(lambda: heard == [2]), "it notices when it's done, and what nobody heard"
    m.say("Three", then=lambda: heard.append(3))
    assert until(lambda: speaker.said[-1] == "Three.")
    m.hush()
    assert until(lambda: speaker.said[-1] == "") and until(lambda: not m.speaking)
    m.say("Never mind."), m.hush()
    assert until(lambda: not m.speaking) and m.voices() == [v[0] for v in VOICES]
    m.close()
    assert until(lambda: speaker.left) and speaker.thread == {"mouth"} and heard == [2]
    m.say("Four", then=lambda: heard.append(4)), m.hush(), m.close()
    time.sleep(0.05)
    assert "Four." not in speaker.said and heard == [2, 4], "nobody waits forever for a voice that is gone"


def test_escape_is_enough_to_silence_it(speaker, monkeypatch):
    m, heard = Mouth(), []
    m.say("A long story.", then=lambda: heard.append(1))
    assert until(lambda: speaker.said)
    monkeypatch.setattr(mouth_module, "_escape", lambda: True)
    assert until(lambda: speaker.said[-1] == "", 0.2) and until(lambda: not m.speaking, 0.2) and not heard
    m.close()


def test_windows_never_finishing_is_no_reason_to_wait_forever(speaker, monkeypatch):
    monkeypatch.setattr(mouth_module, "PATIENCE", (0.05, 0.01))
    monkeypatch.setattr(speaker, "WaitUntilDone", lambda _: False)
    m, heard = Mouth(), []
    m.say("Hello", then=lambda: heard.append(1))
    assert until(lambda: heard == [1]) and not m.speaking
    m.close()


def test_choosing_a_voice(speaker):
    pick = lambda wanted: mouth_module._choose(speaker.voices, wanted)
    assert pick("microsoft hazel - english (great britain)").name == VOICES[1][0]
    assert pick("Somebody who left").name == VOICES[3][0]
    speaker.voices.pop()
    assert pick("").name == VOICES[2][0]
    del speaker.voices[2]
    assert pick("") is None


def test_no_loudspeaker_no_voices_no_windows(speaker, monkeypatch):
    m = Mouth()
    speaker.broken = True
    m.say("Hello")
    assert until(lambda: not m.speaking) and not speaker.said
    speaker.broken = False
    m.say("Again")
    assert until(lambda: speaker.said == ["Again."])
    m.close()
    speaker.voices = []
    mute = Mouth()
    mute.say("Hello")
    assert mute.voices() == [] and until(lambda: not mute.speaking)
    mute.say("Hello"), mute.close()
    monkeypatch.undo()
    if sys.platform != "win32":
        nowhere = Mouth("Zira")
        nowhere.say("Hello")
        assert nowhere.voices() == [] and until(lambda: not nowhere.speaking)
        nowhere.close()


# --- the voice that sounds like a person ---

from sky.voice import natural as natural_module  # noqa: E402
from sky.voice.natural import PEOPLE, SOMEBODY, Natural, aloud  # noqa: E402


@pytest.mark.parametrize("text, spoken", [
    (r"Saved as C:\Users\Sam\My files\report.pdf.", "Saved as report.pdf."), (r"It's in D:\Games now", "It's in Games now"),
    ("Discord.exe is using 3 GB.", "Discord is using 3 GB."), ("Press Ctrl+Alt+B, or Win+D.", "Press Control Alt B, or Win D."),
    ("An RTX 3080 and a GTX 1660, not an RTX 5000.", "An RTX 30 80 and a GTX 16 60, not an RTX 50 hundred."),
    ("Pi is 3.14159, about 3.14.", "Pi is 3 point 1 4 1 5 9, about 3.14."), ("C++ and 2+2=4", "C++ and 2+2=4"),
    ("my_file is here", "my file is here"), ("It's 10:30 at a/b.", "It's 10:30 at a/b.")])
def test_written_things_the_way_people_say_them(text, spoken):
    assert aloud(text) == spoken


def test_everybody_it_can_sound_like_is_here():
    folder = Path(natural_module.__file__).parent / "people"
    assert {f.stem for f in folder.iterdir()} == {*PEOPLE, "LICENSE"} and SOMEBODY in PEOPLE
    for name, (like, gain) in PEOPLE.items():
        looks = np.load(folder / f"{name}.npy")
        assert looks.shape == (125, 512) and looks.dtype == np.float16 and np.isfinite(looks).all() and like and .8 < gain < 1.6
    assert sum(like.startswith("British") for like, _gain in PEOPLE.values()) >= 8


class Sound:
    """What the engine hands out: a tenth of a second for every word."""
    def __init__(self, engine, text, voice):
        self.engine, self.pieces, self.closed = engine, [np.full(2400, .5, "float32") for _ in text.split()], False
        engine.said.append((text, voice))
    def __iter__(self): return self
    def __next__(self):
        if self.engine.breaks:
            raise RuntimeError("no idea how to say that")
        if not self.pieces:
            raise StopIteration
        return self.pieces.pop()
    def __enter__(self): return self
    def __exit__(self, *_): self.closed = True


class Engine:
    made, said, breaks = [], [], False
    def __init__(self, folder, **how):
        self.known = {}
        Engine.made.append((folder, how))
    def add_voice_from_embedding(self, name, looks): self.known[name] = looks.shape, str(looks.dtype)
    def stream(self, text, voice):
        assert self.known[voice] == ((125, 512), "float32")
        self.sound = Sound(self, text, voice)
        return self.sound


class Speaker:
    """A loudspeaker that takes its time, like all of them, only ten times faster."""
    made, missing, stuck, dies = [], False, False, False
    def __init__(self, rate):
        if Speaker.missing:
            raise OSError("no loudspeaker")
        self.rate, self.given, self.began, self.loudest, self.closed, self.waits = rate * 10, 0, time.monotonic(), 0.0, False, 0.0
        Speaker.made.append(self)
    def play(self, samples):
        if Speaker.dies and self.given > 9000:
            raise OSError("the loudspeaker is gone")
        self.given += len(samples)
        self.loudest = max(self.loudest, float(abs(samples).max()))
    @property
    def heard(self): return 0 if Speaker.stuck else min(int(((self.waits or time.monotonic()) - self.began) * self.rate), self.given)
    @property
    def busy(self): return self.heard < self.given
    @property
    def ahead(self): return (self.given - self.heard) / self.rate
    def pause(self, on):
        self.began, self.waits = (self.began, time.monotonic()) if on else (self.began + time.monotonic() - self.waits, 0.0)
    def close(self): self.closed = True


@pytest.fixture
def natural(monkeypatch, tmp_path, speaker):
    monkeypatch.setitem(sys.modules, "ptts", types.SimpleNamespace(TTS=Engine, set_num_threads=lambda n: None))
    monkeypatch.setattr(natural_module, "Loudspeaker", Speaker)
    for thing, names in ((Engine, dict(made=[], said=[], breaks=False)), (Speaker, dict(made=[], missing=False, stuck=False, dies=False))):
        for name, value in names.items():
            monkeypatch.setattr(thing, name, value)
    made = Natural(tmp_path / "phonon")
    made.__dict__["possible"] = True
    made.get = lambda: ((tmp_path / "phonon").mkdir(), [(tmp_path / "phonon" / name).write_text("x") for name in natural_module.FILES])
    return made


def test_a_natural_voice_once_it_is_there(natural, speaker):
    levels, heard, m = [], [], Mouth("", natural)
    m.on_level = levels.append
    m.get_ready(), m.say("One.")
    assert until(lambda: speaker.said == ["One."]) and until(lambda: not m.speaking), "Windows talks until the other voice is here"
    natural.get()
    m.say("Done, I opened Spotify.exe for you.", then=lambda: heard.append(1))
    assert m.speaking and until(lambda: heard == [1]) and not m.speaking
    assert Engine.said == [("Done, I opened Spotify for you.", "Maeve")] and Engine.made == [(str(natural._folder), dict(lang="en", quant="q8", rewrites="all"))]
    assert abs(Speaker.made[0].loudest - .5 * PEOPLE["Maeve"][1]) < .01 and Speaker.made[0].closed and Speaker.made[0].given == 1500 + 6 * 2400 + 3000
    assert max(levels) > .9 and levels[-1] == 0 and speaker.said == ["One."]
    m.use("Hugh"), m.say("Two.")
    assert until(lambda: Engine.said[-1] == ("Two.", "Hugh")) and len(Engine.made) == 1
    m.use(VOICES[0][0]), m.say("Three.")
    assert until(lambda: speaker.said[-1] == "Three.") and speaker.Voice == VOICES[0][0]
    m.use("Freya"), m.rest(), m.say("Four.")
    assert until(lambda: Engine.said[-1] == ("Four.", "Freya")) and len(Engine.made) == 2, "it gave its memory back in between"
    m.close()
    assert until(lambda: natural._engine is None)


def test_the_loudness_belongs_to_the_moment():
    loud, at, rng = natural_module._Loudness(), 0, np.random.default_rng(1)
    changes = []
    for n in range(60):                             # pieces of all lengths, loud and silent in turns
        length = int(rng.integers(500, 5000))
        loud.add(np.full(length, .3 * (n % 2), "float32"))
        changes.append((at, n % 2)), (at := at + length)
    for (begin, on), (end, _on) in zip(changes, changes[1:]):
        if end - begin > 1300:
            assert (loud.at((begin + end) // 2) > .8) == bool(on)
    assert loud.at(at + 10_000) == 0


def test_it_never_begins_with_too_little(natural, monkeypatch):
    natural.get()
    monkeypatch.setattr(natural_module, "ENOUGH", .35)
    m, line = Mouth("", natural), []
    play = Speaker.play
    monkeypatch.setattr(Speaker, "play", lambda self, x: (line.append((len(x), self.given)), play(self, x))[1])
    m.say("one two three four five six")
    assert until(lambda: not m.speaking)
    assert [n for n, _ in line] == [1500] + [2400] * 6 + [3000]
    assert Speaker.made[0].given == 1500 + 6 * 2400 + 3000
    m.say("Hi")
    assert until(lambda: not m.speaking) and Speaker.made[1].given == 1500 + 2400 + 3000, "a short one doesn't wait for more"
    m.close()


def test_the_natural_voice_stops_at_once(natural):
    natural.get()
    m, heard = Mouth("Maeve", natural), []
    m.say("word " * 200, then=lambda: heard.append(1))
    assert until(lambda: Speaker.made) and until(lambda: Speaker.made[0].given > 30000)
    began = time.monotonic()
    m.hush()
    assert until(lambda: not m.speaking) and time.monotonic() - began < .1
    assert Speaker.made[0].closed and natural._engine.sound.closed and Speaker.made[0].given < 1.7 * 240000, "and little was made for nothing"
    m.say("Two."), m.say("Three.", then=lambda: heard.append(3))
    assert until(lambda: heard == [3]) and Engine.said[-1][0] == "Three."
    m.close()


def test_it_waits_in_the_middle_of_a_word_and_goes_on_from_there(natural, monkeypatch):
    natural.get()
    monkeypatch.setattr(natural_module, "STUCK", .15)
    m, heard, told = Mouth("Maeve", natural), [], []
    m.echo = types.SimpleNamespace(begin=lambda rate: told.append(("begin", rate)), play=lambda piece: told.append(("play", len(piece))), at=lambda seconds: told.append(("at", seconds)),
                                   pause=lambda on: told.append(("pause", on)), end=lambda: told.append(("end",)))
    m.say("word " * 60, then=lambda: heard.append(1))
    assert until(lambda: Speaker.made) and until(lambda: Speaker.made[0].heard > 20000)
    m.hold(True)
    assert until(lambda: Speaker.made[0].waits), "within a moment"
    place = Speaker.made[0].heard
    time.sleep(.3)
    assert Speaker.made[0].heard == place and m.speaking and heard == [], "and waiting isn't being stuck"
    m.hold(False)
    assert until(lambda: heard == [1]) and Speaker.made[0].given == 1500 + 60 * 2400 + 3000, "nothing is lost"
    assert told[0] == ("begin", 24000) and told[-1] == ("end",) and [t for t in told if t[0] == "pause"] == [("pause", True), ("pause", False)]
    assert sum(t[1] for t in told if t[0] == "play") == Speaker.made[0].given, "whoever listens knows every bit of it"
    m.say("One more."), m.hold(True), m.hush()
    assert until(lambda: not m.speaking), "it can be told to stop while it waits"
    m.say("Two."), m.close()


def test_faster_and_slower(natural, speaker):
    m = Mouth("", natural, 150)
    m.say("Hello there.")
    assert until(lambda: speaker.said == ["Hello there."]) and speaker.Rate == 4 and until(lambda: not m.speaking)
    natural.get()
    m.say("one two three four five six")
    assert until(lambda: Engine.said) and until(lambda: not m.speaking)
    assert Speaker.made[0].given == pytest.approx(1500 + 6 * 2400 / 1.5 + 3000, abs=400)
    m.speed = 80
    m.say("one two three four five six")
    assert until(lambda: len(Speaker.made) == 2) and until(lambda: not m.speaking) and Speaker.made[1].given == pytest.approx(1500 + 6 * 2400 / .8 + 3000, abs=400)
    m.close()


def test_trouble_with_the_natural_voice(natural, speaker, monkeypatch):
    natural.get()
    m, heard = Mouth("", natural), []
    Engine.breaks = True
    m.say("One.")
    assert until(lambda: speaker.said == ["One."]), "then Windows says it"
    Engine.breaks = False
    assert until(lambda: not m.speaking)
    m.say("Привет, мир!")
    assert until(lambda: speaker.said[-1] == "Привет, мир!") and until(lambda: not m.speaking)
    Speaker.dies = True
    m.say("word " * 40, then=lambda: heard.append(1))
    assert until(lambda: heard == [1]) and len(speaker.said) == 2, "half of it was heard, so nobody starts all over"
    Speaker.dies, Speaker.stuck = False, True
    monkeypatch.setattr(natural_module, "STUCK", .1)
    m.say("Hello there.", then=lambda: heard.append(2))
    assert until(lambda: heard == [1, 2]) and not m.speaking
    Speaker.stuck, Speaker.missing = False, True
    m.say("Two.")
    assert until(lambda: speaker.said[-1] == "Two."), "maybe Windows knows a way"
    m.close()


def test_only_where_it_can_work(natural, speaker, monkeypatch):
    natural.get()
    natural.__dict__["possible"] = False
    m = Mouth("Maeve", natural)
    m.get_ready(), m.say("One.")
    assert until(lambda: speaker.said == ["One."]) and speaker.Voice == VOICES[3][0] and not Engine.made
    m.close()
    monkeypatch.setitem(sys.modules, "ptts", None)
    assert not Natural(natural._folder).possible


def test_getting_the_natural_voice(monkeypatch, tmp_path):
    asked = {}
    monkeypatch.setattr(ears, "fetch", lambda *a: asked.update(zip(("repository", "megabytes", "folder", "files", "what", "on_progress", "cancel", "revision"), a)))
    made = Natural(tmp_path / "phonon")
    assert not made.installed()
    with pytest.raises(EarsError):
        made.download(print, threading.Event())
    over = threading.Event()
    over.set()
    made.download(print, over)
    assert asked["repository"] == "gradium/phonon-31m-en" and len(asked["revision"]) == 40 and asked["folder"] == tmp_path / "phonon"
    assert all(re.fullmatch(asked["files"], name) for name in natural_module.FILES) and not re.fullmatch(asked["files"], "model.safetensors")
