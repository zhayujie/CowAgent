"""The guest page's voice input is converted to WAV before recognition.

Baidu, Ali, Xunfei and Tencent ASR only read WAV, so the visitor's webm
recording has to be converted first, as chat channels already do.
"""

import glob
import json
import os
import tempfile
import types
import wave
from unittest.mock import patch

import pytest

import channel.web.api.guest as guest_api
from bridge.reply import Reply, ReplyType
from voice import audio_convert


def _fake_any_to_wav(src, dst):
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 160)


def _broken_any_to_wav(src, dst):
    raise ImportError("pydub is required for audio conversion")


class _Pages:
    def allow_ip(self, key, limit, window=60.0):
        return True


@pytest.fixture
def recognise(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def run(filename):
        seen = []

        def fetch(path):
            assert os.path.isfile(path)
            seen.append(path)
            if path.endswith(".wav"):
                with wave.open(path, "rb") as w:  # what Baidu/Ali/Xunfei do
                    w.readframes(w.getnframes())
            return Reply(ReplyType.TEXT, "hello")

        file_obj = types.SimpleNamespace(filename=filename)
        with patch.object(guest_api, "_load_share", lambda token: types.SimpleNamespace(slug="s")), \
                patch.object(guest_api, "_visitor", lambda state: "v"), \
                patch.object(guest_api, "_asr_available", lambda: True), \
                patch.object(guest_api, "get_pages", lambda: _Pages()), \
                patch.object(guest_api, "_client_ip", lambda: "1.2.3.4"), \
                patch.object(guest_api.web, "ctx", types.SimpleNamespace(env={"CONTENT_LENGTH": "1024"})), \
                patch.object(guest_api.web, "header", lambda *a: None), \
                patch.object(guest_api, "_multipart_lists", lambda *a, **k: {"file": [file_obj]}), \
                patch.object(guest_api, "_first_value", lambda params, name: file_obj), \
                patch.object(guest_api, "_read_uploaded_file_bytes_limited", lambda f, n: b"\x1aE\xdf\xa3webm"), \
                patch("bridge.bridge.Bridge", lambda: types.SimpleNamespace(fetch_voice_to_text=fetch)):
            result = json.loads(guest_api.GuestVoiceHandler().POST("token"))
        return result, seen, glob.glob(os.path.join(str(tmp_path), "guest_voice_*"))

    return run


@pytest.mark.parametrize("filename", ["recording.webm", "recording.ogg", "recording.mp4"])
def test_browser_recording_is_recognised_as_wav(recognise, monkeypatch, filename):
    monkeypatch.setattr(audio_convert, "any_to_wav", _fake_any_to_wav)
    result, seen, left = recognise(filename)
    assert result == {"status": "success", "text": "hello"}
    assert len(seen) == 1 and seen[0].endswith(".wav")
    assert left == []


def test_recording_is_used_as_is_when_conversion_fails(recognise, monkeypatch):
    monkeypatch.setattr(audio_convert, "any_to_wav", _broken_any_to_wav)
    result, seen, left = recognise("recording.webm")
    assert result == {"status": "success", "text": "hello"}
    assert len(seen) == 1 and seen[0].endswith(".webm")
    assert left == []
