from types import SimpleNamespace

import pytest

from voice.linkai import linkai_voice as module


@pytest.mark.parametrize("suffix", ["", "/"])
@pytest.mark.parametrize("method, endpoint", [("voiceToText", "transcriptions"), ("textToVoice", "speech")])
def test_audio_endpoint_has_one_separator(tmp_path, monkeypatch, suffix, method, endpoint):
    monkeypatch.setattr(module, "conf", lambda: {"linkai_api_base": "https://api.link-ai.tech" + suffix,
                                                 "linkai_api_key": "test"})
    monkeypatch.setattr(module, "apply_client_source", lambda h: h)
    monkeypatch.setattr(module, "apply_cloud_user", lambda h: h)
    urls = []

    def post(url, **kwargs):
        urls.append(url)
        return SimpleNamespace(status_code=503, json=lambda: {}, close=lambda: None)

    monkeypatch.setattr(module.requests, "post", post)
    source = tmp_path / "voice.wav"
    source.write_bytes(b"voice")
    getattr(module.LinkAIVoice(), method)(str(source) if method == "voiceToText" else "hello")
    assert urls == ["https://api.link-ai.tech/v1/audio/" + endpoint]
