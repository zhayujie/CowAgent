"""The streaming providers besides DashScope: Doubao Speech and the relaying model APIs."""

import gzip
import json
import struct
import wave

import pytest

from bridge.reply import ReplyType
from voice import relay_asr
from voice.live import LiveError, Result
from voice.volcengine import live_asr as volcengine
from voice.volcengine import volcengine_voice


class Socket:
    """Plays back what a server sends and keeps what it is sent."""

    def __init__(self, *incoming):
        self.incoming = list(incoming)
        self.sent = []

    def recv(self):
        return self.incoming.pop(0) if self.incoming else b""

    def send(self, data):
        self.sent.append(data)

    send_binary = send

    def close(self, timeout=None):
        pass


@pytest.fixture
def connect(monkeypatch):
    def use(*incoming):
        socket = Socket(*incoming)
        monkeypatch.setattr("websocket.create_connection", lambda url, **options: socket)
        return socket
    return use


def answer(sentences, last=False, packed=False):
    body = json.dumps({"result": {"utterances": sentences}}).encode()
    if packed:
        body = gzip.compress(body)
    # With a sequence number, as the service sends them.
    return bytes([0x11, 0x90 | (0x3 if last else 0x1), 0x10 | packed, 0]) + struct.pack(">iI", 1, len(body)) + body


def test_doubao_sentences_become_final_one_by_one(monkeypatch, connect):
    monkeypatch.setattr(volcengine, "conf", lambda: {"volcengine_speech_api_key": "k"})
    first = {"text": "one.", "definite": True, "end_time": 900}
    socket = connect(answer([]), answer([{"text": "on"}]), answer([first, {"text": "tw"}], packed=True),
                     answer([first, {"text": "two.", "definite": True, "end_time": 1800}], last=True))
    connection = volcengine.factory({"CowAgent": 50})()
    connection.open()
    config = json.loads(socket.sent[0][8:])
    assert json.loads(config["request"]["corpus"]["context"]) == {"hotwords": [{"word": "CowAgent"}]}
    connection.send(b"\1\2")
    connection.finish()
    assert socket.sent[1][:8] == bytes([0x11, 0x20, 0, 0, 0, 0, 0, 2])
    assert socket.sent[2][1] == 0x22
    assert list(connection.results()) == [
        Result("on", False), Result("one.", True, 900), Result("tw", False), Result("two.", True, 1800)]


def test_a_doubao_error_is_raised(connect):
    connect(bytes([0x11, 0xF0, 0, 0]) + struct.pack(">II", 45000001, 3) + b"bad")
    with pytest.raises(LiveError, match="45000001: bad"):
        volcengine.VolcengineTranscriber("wss://x", "k", "m", {}).open()


@pytest.mark.parametrize("key,headers", [
    ("abc", {"X-Api-Key": "abc"}),
    ("12: tok", {"X-Api-App-Key": "12", "X-Api-Access-Key": "tok"}),
])
def test_both_kinds_of_doubao_keys(key, headers):
    assert volcengine.auth_headers(key) == headers


def test_a_file_goes_to_doubao_whole(monkeypatch, connect, tmp_path):
    monkeypatch.setattr(volcengine, "conf", lambda: {"volcengine_speech_api_key": "k"})
    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\1\0" * 8000)
    connect(answer([]), answer([{"text": "hello", "definite": True}], last=True))
    reply = volcengine_voice.VolcengineVoice().voiceToText(str(path))
    assert (reply.type, reply.content) == (ReplyType.TEXT, "hello")
    connect(answer([]), answer([], last=True))
    reply = volcengine_voice.VolcengineVoice().voiceToText(str(path))
    assert reply.type == ReplyType.ERROR and reply.no_speech


def test_a_relayed_recognition(monkeypatch, connect):
    monkeypatch.setattr(relay_asr, "conf", lambda: {})
    socket = connect('{"type":"started"}', '{"type":"result","text":"hi","final":false}',
                     '{"type":"result","text":"hi.","final":true,"end_ms":700}', '{"type":"finished"}')
    connection = relay_asr.relay_factory("https://api.example/v1/", {}, ("live",), {"CowAgent": 50})()
    assert connection._url == "wss://api.example/v1/audio/transcriptions/stream"
    connection.open()
    assert json.loads(socket.sent[0]) == {"type": "start", "hotwords": {"CowAgent": 50}, "polish": True}
    assert list(connection.results()) == [Result("hi", False), Result("hi.", True, 700)]


def test_a_relayed_error_is_raised(connect):
    connect('{"type":"error","code":402,"message":"no credit"}')
    with pytest.raises(LiveError, match="402: no credit"):
        relay_asr.RelayTranscriber("wss://x", {}, {}).open()


@pytest.mark.parametrize("config,streams", [
    ({}, True),
    ({"voice_to_text": "linkai", "voice_to_text_model": "live"}, True),
    ({"voice_to_text": "linkai", "voice_to_text_model": "whisper-1"}, False),
    ({"voice_to_text_model": "whisper-1"}, True),
])
def test_a_relayed_model_for_files_turns_streaming_off(monkeypatch, config, streams):
    monkeypatch.setattr(relay_asr, "conf", lambda: config)
    assert (relay_asr.relay_factory("https://x/v1", {}, ("live",), {}) is not None) == streams


def test_a_speech_vendor_is_not_offered_for_chat():
    from channel.web.api.models import ModelsHandler
    from channel.web.core.providers import PROVIDER_MODELS, chat_provider_ids
    assert "volcengine" in PROVIDER_MODELS and "volcengine" not in chat_provider_ids()
    assert "volcengine" not in ModelsHandler._chat_capability({})["providers"]
