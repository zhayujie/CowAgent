"""Live transcription: no audio is lost or taken twice, whatever the connection does."""

import base64
import json
import queue
import threading
import time
from types import SimpleNamespace

import pytest

from channel.web.api import voice_live
from voice import live
from voice.dashscope import live_asr
from voice.live import BYTES_PER_MS, LiveError, LiveSession, Result

SECOND = 1000 * BYTES_PER_MS


class Provider:
    """A streaming provider whose answers the test decides."""

    def __init__(self, refuse=0):
        self.connections = []
        self.refuse = refuse

    def __call__(self):
        connection = Connection(self.refuse > 0)
        self.refuse -= 1
        self.connections.append(connection)
        return connection


class Connection(live.Transcriber):
    def __init__(self, refused):
        self.refused = refused
        self.heard = bytearray()
        self.finished = threading.Event()
        self.answers = queue.Queue()

    def open(self):
        if self.refused:
            raise OSError("refused")

    def send(self, pcm):
        self.heard.extend(pcm)

    def finish(self):
        self.finished.set()

    def results(self):
        while True:
            answer = self.answers.get(timeout=5)
            if answer is None:
                return
            if isinstance(answer, Exception):
                raise answer
            yield answer

    def close(self):
        self.answers.put(OSError("closed"))

    def say(self, text, final=False, end_ms=None):
        self.answers.put(Result(text, final, end_ms))


def until(check):
    deadline = time.monotonic() + 3
    while not check():
        assert time.monotonic() < deadline, "nothing happened"
        time.sleep(0.005)


def pcm(ms, value=1):
    return bytes([value]) * (ms * BYTES_PER_MS)


def texts(session):
    return [(s["text"], s["final"]) for s in session.state()["sentences"]]


@pytest.fixture
def files():
    """What was recognised as a file, and the text that gave."""
    seen = []

    def recognise(audio):
        seen.append(audio)
        return "from the file"
    recognise.seen = seen
    return recognise


def finish_with(session, connection, *answers):
    """End the session while the provider sends its last answers."""
    ending = threading.Thread(target=session.end)
    ending.start()
    assert connection.finished.wait(3)
    for answer in answers:
        connection.answers.put(answer)
    connection.answers.put(None)
    ending.join(3)
    assert not ending.is_alive()


def test_text_is_there_while_speech_goes_on(files):
    provider = Provider()
    session = LiveSession(provider, files)
    session.add(0, pcm(1000))
    until(lambda: provider.connections and len(provider.connections[0].heard) == SECOND)
    connection = provider.connections[0]
    connection.say("hello")
    until(lambda: texts(session) == [("hello", False)])
    connection.say("hello world.", True, 900)
    until(lambda: texts(session) == [("hello world.", True)])
    assert session.state()["settled"] == 900 * BYTES_PER_MS
    finish_with(session, connection, Result("bye.", True, 1000))
    assert texts(session) == [("hello world.", True), ("bye.", True)]
    assert not files.seen


def test_a_piece_sent_again_is_taken_once(files):
    session = LiveSession(None, files)
    session.add(0, b"aabb")
    session.add(0, b"aabb")
    session.add(2, b"bbcc")
    assert session.received == 6
    with pytest.raises(LiveError):
        session.add(10, b"dd")


def test_a_lost_connection_goes_on_after_the_last_sentence(files):
    provider = Provider()
    session = LiveSession(provider, files)
    session.add(0, pcm(1000, 1) + pcm(1000, 2))
    until(lambda: provider.connections and len(provider.connections[0].heard) == 2 * SECOND)
    provider.connections[0].say("one.", True, 1000)
    provider.connections[0].say("tw")
    provider.connections[0].answers.put(OSError("reset"))
    until(lambda: len(provider.connections) == 2 and len(provider.connections[1].heard) == SECOND)
    assert provider.connections[1].heard == pcm(1000, 2)
    # Times of the new connection count from where it began.
    finish_with(session, provider.connections[1], Result("two.", True, 1000))
    assert texts(session) == [("one.", True), ("two.", True)]
    assert session.state()["settled"] == 2 * SECOND


def test_what_streaming_can_not_recognise_goes_out_as_a_file(files):
    session = LiveSession(Provider(refuse=99), files)
    session.add(0, pcm(1000))
    session.end()
    assert files.seen == [pcm(1000)]
    assert texts(session) == [("from the file", True)]


def test_a_provider_that_never_answers_is_not_waited_for(files, monkeypatch):
    monkeypatch.setattr(live, "FINISH_SECONDS", 0.1)
    provider = Provider()
    session = LiveSession(provider, files)
    session.add(0, pcm(1000))
    until(lambda: provider.connections and provider.connections[0].heard)
    provider.connections[0].say("half a")
    until(lambda: texts(session))
    session.end()
    assert texts(session) == [("from the file", True)]
    provider.connections[0].say("too late", True, 1000)
    time.sleep(0.05)
    assert texts(session) == [("from the file", True)]


def test_text_on_screen_survives_a_failing_end(monkeypatch):
    monkeypatch.setattr(live, "FINISH_SECONDS", 0.1)

    def recognise(audio):
        raise LiveError("no balance")
    provider = Provider()
    session = LiveSession(provider, recognise)
    session.add(0, pcm(1000))
    until(lambda: provider.connections)
    provider.connections[0].say("half a")
    until(lambda: texts(session))
    session.end()
    assert texts(session) == [("half a", True)]
    with pytest.raises(LiveError):
        silent = LiveSession(None, recognise)
        silent.add(0, pcm(1000))
        silent.end()


def test_ending_twice_recognises_once(files):
    session = LiveSession(None, files)
    session.add(0, pcm(1000))
    session.end()
    session.end()
    assert len(files.seen) == 1 and len(texts(session)) == 1


def test_a_tap_without_audio_is_no_request(files):
    session = LiveSession(None, files)
    session.add(0, pcm(100))
    session.end()
    assert not files.seen and not texts(session)


def test_audio_is_dropped_once_settled_unless_kept(files):
    for keep in (False, True):
        provider = Provider()
        session = LiveSession(provider, files, keep_audio=keep)
        session.add(0, pcm(1000))
        until(lambda: provider.connections and len(provider.connections[0].heard) == SECOND)
        provider.connections[0].say("one.", True, 600)
        until(lambda: texts(session))
        assert len(session._pcm) == (SECOND if keep else 400 * BYTES_PER_MS)
        assert len(session.audio()) == (SECOND if keep else 0)
        session.close()


def test_the_first_provider_decides_whether_text_comes_live(monkeypatch):
    asked = []
    monkeypatch.setattr(live, "transcriber_factory", lambda provider, names: asked.append(provider))
    monkeypatch.setattr("bridge.bridge.Bridge", lambda: SimpleNamespace(voice_to_text_providers=lambda: ["deepseek", "linkai"]))
    assert not live.start_session().live
    assert asked == ["deepseek"]


def test_a_provider_streams_only_with_a_key(monkeypatch):
    monkeypatch.setattr(live, "conf", lambda: {})
    monkeypatch.setattr(live_asr, "conf", lambda: {"dashscope_api_key": "k"})
    assert live.transcriber_factory("deepseek") is None
    assert live.transcriber_factory("dashscope") is not None
    monkeypatch.setattr(live_asr, "conf", lambda: {})
    assert live.transcriber_factory("dashscope") is None


def test_picking_a_model_for_files_turns_streaming_off(monkeypatch):
    config = {"dashscope_api_key": "k", "voice_to_text": "dashscope"}
    monkeypatch.setattr(live_asr, "conf", lambda: config)
    assert live_asr.factory({}) is not None
    config["voice_to_text_model"] = live_asr.DEFAULT_MODEL
    assert live_asr.factory({}) is not None
    config["voice_to_text_model"] = "qwen3-asr-flash"
    assert live_asr.factory({}) is None
    # Left over from another provider, it says nothing about this one.
    config["voice_to_text"] = ""
    assert live_asr.factory({}) is not None


def test_the_console_offers_the_streaming_model_first():
    from channel.web.api.models import ModelsHandler
    card = ModelsHandler._asr_capability({"deepseek_api_key": "sk-real-key-1", "dashscope_api_key": "sk-real-key-2"})
    assert card["suggested_provider"] == card["providers"][0] == "dashscope"
    assert card["streaming_providers"] == ["dashscope", "volcengine", "cowagent", "linkai"]
    assert card["providers"][:3] == ["dashscope", "volcengine", "deepseek"]
    assert card["provider_models"]["dashscope"][0]["value"] == live_asr.DEFAULT_MODEL


def test_the_suggested_provider_follows_the_main_model():
    from channel.web.api.models import ModelsHandler
    keys = {f"{name}_api_key": f"sk-real-key-{name}" for name in ("deepseek", "cowagent", "linkai")}

    def suggested(**config):
        return ModelsHandler._asr_capability({**keys, **config})["suggested_provider"]

    assert suggested(bot_type="linkai") == "linkai"
    assert suggested(bot_type="cowagent") == "cowagent"
    assert suggested(bot_type="deepseek") == suggested(bot_type="claudeAPI") == "deepseek"
    assert suggested(bot_type="custom:mine") == "custom:mine"
    assert suggested(bot_type="linkai", dashscope_api_key="sk-real-key-q") == "dashscope"
    assert suggested(bot_type="linkai", voice_to_text="zhipu") == ""


def test_hotwords_fit_the_limits_of_the_api(monkeypatch):
    monkeypatch.setattr(live, "conf", lambda: {"voice_hotwords": ["Kubernetes", " ", 3]})
    words = live.hotwords(["Research helper", "CowAgent"])
    assert words == {"CowAgent": 50, "Kubernetes": 50, "Research helper": 4}
    many = {f"word{i}": 50 for i in range(60)}
    many.update({"一二三四五六七八九十一二三四五六": 4, "a b c d e f g h": 4})
    accepted = live_asr._vocabulary(many)
    assert len(accepted) == 60 and list(accepted.values()).count(50) == 50


@pytest.mark.parametrize("base,url", [
    ("", live_asr.DEFAULT_URL),
    ("https://dashscope-intl.aliyuncs.com/api/v1", "wss://dashscope-intl.aliyuncs.com/api-ws/v1/inference"),
    ("https://dashscope.aliyuncs.com/compatible-mode/v1/", live_asr.DEFAULT_URL),
])
def test_the_socket_follows_the_configured_endpoint(monkeypatch, base, url):
    monkeypatch.setattr(live_asr, "conf", lambda: {"dashscope_api_base": base})
    assert live_asr._url() == url


@pytest.fixture
def call(tmp_path, monkeypatch, files):
    monkeypatch.setattr(voice_live, "_require_auth", lambda: None)
    monkeypatch.setattr(voice_live.web, "header", lambda *args: None)
    monkeypatch.setattr(voice_live, "_scoped_agent_id", lambda body: None)
    monkeypatch.setattr(voice_live, "_get_upload_dir", lambda agent_id: str(tmp_path))
    monkeypatch.setattr(live, "_recognise_file", files)
    monkeypatch.setattr("bridge.bridge.Bridge", lambda: SimpleNamespace(voice_to_text_providers=lambda: ["other"]))

    def run(session_id=None, **body):
        monkeypatch.setattr(voice_live.web, "data", lambda: json.dumps(body).encode())
        handler = voice_live.VoiceLiveAudioHandler() if session_id else voice_live.VoiceLiveHandler()
        return json.loads(handler.POST(session_id) if session_id else handler.POST())
    return run


def test_a_recording_over_http(call, tmp_path, files):
    started = call(keep=True)
    assert started["status"] == "success" and started["live"] is False
    audio = base64.b64encode(pcm(1000)).decode()
    assert call(started["id"], offset=0, audio=audio) == {"status": "success", "sentences": [], "settled": 0}
    ended = call(started["id"], end=True)
    assert ended["sentences"] == [{"text": "from the file", "final": True}] and ended["audio_url"]
    assert [p.suffix for p in tmp_path.iterdir()] == [".wav"]
    # The answer got lost: asking again gives the same one.
    assert call(started["id"], end=True) == ended
    assert len(files.seen) == 1


def test_a_cancelled_recording_leaves_nothing(call, tmp_path, files):
    started = call(keep=True)
    call(started["id"], offset=0, audio=base64.b64encode(pcm(1000)).decode())
    call(started["id"], cancel=True)
    assert call(started["id"], end=True)["status"] == "error"
    assert not files.seen and not list(tmp_path.iterdir())


def test_bad_audio_is_an_error(call):
    started = call()
    assert call(started["id"], offset=0, audio="###")["status"] == "error"
