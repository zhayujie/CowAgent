from pathlib import Path
from types import SimpleNamespace

import pytest

from bridge.reply import ReplyType
from voice.minimax import minimax_voice as module


@pytest.fixture
def synthesize(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "conf", lambda: {})
    monkeypatch.setattr(module.TmpDir, "path", lambda self: str(tmp_path) + "/")

    def run(lines):
        response = SimpleNamespace(
            status_code=200,
            headers={},
            raise_for_status=lambda: None,
            iter_lines=lambda: iter(lines),
            close=lambda: None,
        )
        monkeypatch.setattr(module.requests, "post", lambda *args, **kwargs: response)
        return module.MinimaxVoice().textToVoice("hello")

    return run


def test_provider_error_after_audio_does_not_publish_partial_clip(synthesize, tmp_path):
    reply = synthesize([
        b'data: {"data":{"status":1,"audio":"616263"},"base_resp":{"status_code":0}}',
        b'data: {"base_resp":{"status_code":1000,"status_msg":"synthesis failed"}}',
    ])
    assert reply.type == ReplyType.ERROR
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("final_audio", [b"", b"616263"])
def test_successful_audio_is_published_once(synthesize, final_audio):
    reply = synthesize([
        b'data: {"data":{"status":1,"audio":"61"}}',
        b'data: {"data":{"status":1,"audio":"6263"}}',
        b'data: {"data":{"status":2,"audio":"%s"},"base_resp":{"status_code":0}}' % final_audio,
    ])
    assert reply.type == ReplyType.VOICE
    assert Path(reply.content).read_bytes() == b"abc"


@pytest.mark.parametrize("trailer", [[], [b"data: [DONE]"]])
def test_stream_without_final_status_does_not_publish_partial_clip(synthesize, tmp_path, trailer):
    reply = synthesize([b'data: {"data":{"status":1,"audio":"616263"}}', *trailer])
    assert reply.type == ReplyType.ERROR
    assert list(tmp_path.iterdir()) == []
