"""DashScope voice must send ASR and TTS requests to `dashscope_api_base`, also
when no DashScope chat bot has set the SDK base URL before."""

from types import SimpleNamespace

import pytest

pytest.importorskip("dashscope")

import config
from voice.dashscope import dashscope_voice

HOST = "https://ws-1.cn-beijing.maas.aliyuncs.com"
SDK_DEFAULT = "https://dashscope.aliyuncs.com/api/v1"


@pytest.fixture
def used_bases(monkeypatch):
    """Record the SDK base URL in effect at each DashScope call."""
    bases = []

    def fake_call(**kwargs):
        bases.append(dashscope_voice.dashscope.base_http_api_url)
        raise RuntimeError("stop before the request")

    monkeypatch.setattr(dashscope_voice.dashscope, "base_http_api_url", SDK_DEFAULT, raising=False)
    monkeypatch.setattr(dashscope_voice.dashscope, "api_key", None, raising=False)
    # Replaced as a whole: other test modules may leave a dashscope stub behind.
    monkeypatch.setattr(dashscope_voice, "MultiModalConversation", SimpleNamespace(call=fake_call))
    return bases


@pytest.mark.parametrize("method, argument", [
    ("voiceToText", "voice.wav"),
    ("textToVoice", "hello"),
])
@pytest.mark.parametrize("configured, expected", [
    (f"{HOST}/api/v1", f"{HOST}/api/v1"),
    (f"{HOST}/compatible-mode/v1", f"{HOST}/api/v1"),
    ("", SDK_DEFAULT),
])
def test_voice_uses_dashscope_api_base(monkeypatch, used_bases, method, argument, configured, expected):
    monkeypatch.setattr(config, "config", config.Config({
        "dashscope_api_key": "key",
        "dashscope_api_base": configured,
    }))

    getattr(dashscope_voice.DashScopeVoice(), method)(argument)

    assert used_bases == [expected]
