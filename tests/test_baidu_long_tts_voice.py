# encoding:utf-8
"""Baidu's long-text synthesis must use the configured speaker.

Short replies go through the SDK with ``per`` from voice/baidu/config.json,
but ``_long_text_synthesis`` sent ``"voice": 0`` to the long-text API, so a
reply over 1024 GBK bytes was read by the default speaker instead of the one
the user picked.
"""
import sys
import types
from unittest.mock import MagicMock, patch

if "aip" not in sys.modules:
    _aip = types.ModuleType("aip")
    _aip.AipSpeech = object
    sys.modules["aip"] = _aip

from voice.baidu.baidu_voice import BaiduVoice  # noqa: E402
from tests.sleep_stub import stub_sleep  # noqa: E402


def _voice(per):
    voice = BaiduVoice.__new__(BaiduVoice)
    voice.lang, voice.ctp, voice.spd, voice.pit, voice.vol = "zh", 1, 5, 5, 5
    voice.per = per
    voice._get_access_token = lambda: "token"
    return voice


def _run_long_synthesis(voice, monkeypatch):
    created = MagicMock()
    created.json.return_value = {"task_id": "task-1"}
    failed = MagicMock()
    failed.json.return_value = {"tasks_info": [{"task_status": "Failure"}]}
    sent = []

    def _post(url, **kwargs):
        if "/create" in url:
            sent.append(kwargs["json"])
            return created
        return failed

    stub_sleep(monkeypatch)
    with patch("voice.baidu.baidu_voice.requests.post", side_effect=_post):
        voice._long_text_synthesis("你好" * 600)
    assert len(sent) == 1
    return sent[0]


def test_long_text_synthesis_uses_configured_speaker(monkeypatch):
    assert _run_long_synthesis(_voice(4), monkeypatch)["voice"] == 4


def test_long_text_synthesis_keeps_default_speaker(monkeypatch):
    assert _run_long_synthesis(_voice(0), monkeypatch)["voice"] == 0
