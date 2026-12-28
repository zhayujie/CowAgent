"""Web voice input is converted to WAV before recognition, like chat channels do.

Baidu, Ali, Xunfei and Tencent ASR only read WAV, so the browser's webm
recording has to be converted first.
"""

import io
import json
import os
import wave
from types import SimpleNamespace

import pytest

from bridge.reply import Reply, ReplyType
from channel.web.api import files
from voice import audio_convert


def _fake_any_to_wav(src, dst):
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 160)


def _broken_any_to_wav(src, dst):
    raise ImportError("pydub is required for audio conversion")


@pytest.fixture
def recognise(tmp_path, monkeypatch):
    def run(filename, transient=False):
        seen = []

        def fetch(path):
            assert os.path.isfile(path)
            seen.append(path)
            if path.endswith(".wav"):
                with wave.open(path, "rb") as w:  # what Baidu/Ali/Xunfei do
                    w.readframes(w.getnframes())
            return Reply(ReplyType.TEXT, "hello")

        params = {"file": SimpleNamespace(filename=filename, file=io.BytesIO(b"\x1aE\xdf\xa3webm"))}
        if transient:
            params["transient"] = "1"
        monkeypatch.setattr(files, "_require_auth", lambda: None)
        monkeypatch.setattr(files.web, "header", lambda *args: None)
        monkeypatch.setattr(files, "_raw_web_input", lambda: params)
        monkeypatch.setattr(files, "_scoped_agent_id", lambda params: None)
        monkeypatch.setattr(files, "_get_upload_dir", lambda agent_id: str(tmp_path))
        monkeypatch.setattr("bridge.bridge.Bridge", lambda: SimpleNamespace(fetch_voice_to_text=fetch))
        result = json.loads(files.VoiceAsrHandler().POST())
        return result, seen, sorted(os.listdir(tmp_path))

    return run


@pytest.mark.parametrize("filename", ["recording.webm", "recording.ogg", "recording.mp4"])
def test_browser_recording_is_recognised_as_wav(recognise, monkeypatch, filename):
    monkeypatch.setattr(audio_convert, "any_to_wav", _fake_any_to_wav)
    result, seen, left = recognise(filename)
    assert result["status"] == "success" and result["text"] == "hello"
    assert len(seen) == 1 and seen[0].endswith(".wav")
    # The original recording stays for playback; the wav copy is removed.
    ext = os.path.splitext(filename)[1]
    assert len(left) == 1 and left[0].endswith(ext)
    assert result["audio_url"].split("?")[0] == f"/uploads/{left[0]}"


def test_dictation_removes_both_files(recognise, monkeypatch):
    monkeypatch.setattr(audio_convert, "any_to_wav", _fake_any_to_wav)
    result, seen, left = recognise("recording.webm", transient=True)
    assert result["status"] == "success" and seen[0].endswith(".wav")
    assert left == []


def test_recording_is_used_as_is_when_conversion_fails(recognise, monkeypatch):
    monkeypatch.setattr(audio_convert, "any_to_wav", _broken_any_to_wav)
    result, seen, left = recognise("recording.webm")
    assert result["status"] == "success"
    assert len(seen) == 1 and seen[0].endswith(".webm")
    assert len(left) == 1 and left[0].endswith(".webm")
