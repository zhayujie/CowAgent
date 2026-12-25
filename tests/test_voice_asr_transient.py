"""Dictation only needs the text, so its recordings are deleted once recognised."""

import io
import json
import os
from types import SimpleNamespace

import pytest

from bridge.reply import Reply, ReplyType
from channel.web.api import files


@pytest.fixture
def recognise(tmp_path, monkeypatch):
    def run(transient, reply):
        seen = []

        def fetch(path):
            assert os.path.isfile(path)
            seen.append(path)
            if isinstance(reply, Exception):
                raise reply
            return reply

        params = {"file": SimpleNamespace(filename="recording.webm", file=io.BytesIO(b"audio"))}
        if transient:
            params["transient"] = "1"
        monkeypatch.setattr(files, "_require_auth", lambda: None)
        monkeypatch.setattr(files.web, "header", lambda *args: None)
        monkeypatch.setattr(files, "_raw_web_input", lambda: params)
        monkeypatch.setattr(files, "_scoped_agent_id", lambda params: None)
        monkeypatch.setattr(files, "_get_upload_dir", lambda agent_id: str(tmp_path))
        monkeypatch.setattr("bridge.bridge.Bridge", lambda: SimpleNamespace(fetch_voice_to_text=fetch))
        result = json.loads(files.VoiceAsrHandler().POST())
        assert len(seen) == 1
        return result, os.path.exists(seen[0])

    return run


def test_a_voice_message_keeps_its_recording(recognise):
    result, kept = recognise(False, Reply(ReplyType.TEXT, "hello"))
    assert kept and result["text"] == "hello" and result["audio_url"]


@pytest.mark.parametrize("reply,status", [
    (Reply(ReplyType.TEXT, "hello"), "success"),
    (Reply(ReplyType.ERROR, "no balance"), "error"),
    (None, "error"),
    (RuntimeError("boom"), "error"),
])
def test_dictation_leaves_no_recording(recognise, reply, status):
    result, kept = recognise(True, reply)
    assert not kept
    assert result["status"] == status and not result.get("audio_url")


def test_silence_is_no_failure_while_dictating(recognise):
    silence = Reply(ReplyType.ERROR, "say it again", no_speech=True)
    result, _ = recognise(True, silence)
    assert result["status"] == "success" and result["text"] == ""
    result, _ = recognise(False, silence)
    assert result["status"] == "error" and result["message"] == "say it again"
