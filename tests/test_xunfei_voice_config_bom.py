"""voice/xunfei/config.json must still load when it was saved with a UTF-8 BOM.

The file is edited by hand to fill in the iFlytek APPID, APIKey and APISecret
and the ASR/TTS business arguments. Windows editors such as Notepad save it
with a BOM, ``json.load`` then fails with "Unexpected UTF-8 BOM", and
``XunfeiVoice.__init__`` only logs a warning, so the voice is left without
its credentials and every later speech-to-text or text-to-speech call fails.
"""

import importlib
import json
import sys

import pytest

SETTINGS = {
    "APPID": "app-id",
    "APIKey": "api-key",
    "APISecret": "api-secret",
    "BusinessArgsTTS": {"aue": "lame", "sfl": 1, "vcn": "xiaoyan", "tte": "utf8"},
    "BusinessArgsASR": {"domain": "iat", "language": "zh_cn", "accent": "mandarin"},
}


@pytest.fixture
def xunfei_voice(monkeypatch, tmp_path):
    monkeypatch.delitem(sys.modules, "voice.xunfei.xunfei_voice", raising=False)
    module = importlib.import_module("voice.xunfei.xunfei_voice")
    # The settings file lives next to the module; point it at tmp_path.
    monkeypatch.setattr(module, "__file__", str(tmp_path / "xunfei_voice.py"))
    yield module, tmp_path / "config.json"
    sys.modules.pop("voice.xunfei.xunfei_voice", None)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_the_hand_edited_settings_are_used(xunfei_voice, encoding):
    module, config_path = xunfei_voice
    config_path.write_text(json.dumps(SETTINGS), encoding=encoding)

    voice = module.XunfeiVoice()

    assert (voice.APPID, voice.APIKey, voice.APISecret) == ("app-id", "api-key", "api-secret")
    assert voice.BusinessArgsTTS == SETTINGS["BusinessArgsTTS"]
    assert voice.BusinessArgsASR == SETTINGS["BusinessArgsASR"]
