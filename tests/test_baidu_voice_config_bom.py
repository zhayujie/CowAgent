"""voice/baidu/config.json must still load when it was saved with a UTF-8 BOM.

The file is meant to be edited by hand to set the Baidu TTS speaker, speed,
pitch and volume. Windows editors such as Notepad save it with a BOM,
``json.load`` then fails with "Unexpected UTF-8 BOM", and
``BaiduVoice.__init__`` swallows the error, so the voice is left without its
settings or its SDK client and every later speech-to-text or text-to-speech
call fails.

The Baidu SDK (``baidu-aip``) is not in ``requirements.txt``, so it is stubbed
while the module under test is imported.
"""

import importlib
import json
import sys
import types

import pytest

SETTINGS = {"lang": "zh", "ctp": 1, "spd": 7, "pit": 4, "vol": 9, "per": 4}


class _AipSpeech:
    def __init__(self, app_id, api_key, secret_key):
        self.app_id = app_id


@pytest.fixture
def baidu_voice(monkeypatch, tmp_path):
    aip = types.ModuleType("aip")
    aip.AipSpeech = _AipSpeech
    monkeypatch.setitem(sys.modules, "aip", aip)
    monkeypatch.delitem(sys.modules, "voice.baidu.baidu_voice", raising=False)
    module = importlib.import_module("voice.baidu.baidu_voice")
    # The settings file lives next to the module; point it at tmp_path.
    monkeypatch.setattr(module, "__file__", str(tmp_path / "baidu_voice.py"))
    yield module, tmp_path / "config.json"
    sys.modules.pop("voice.baidu.baidu_voice", None)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_the_hand_edited_settings_are_used(baidu_voice, encoding):
    module, config_path = baidu_voice
    config_path.write_text(json.dumps(SETTINGS), encoding=encoding)

    voice = module.BaiduVoice()

    assert (voice.lang, voice.ctp, voice.spd, voice.pit, voice.vol, voice.per) == (
        "zh", 1, 7, 4, 9, 4,
    )
    assert isinstance(voice.client, _AipSpeech)


def test_a_missing_settings_file_is_still_created_with_the_defaults(baidu_voice):
    module, config_path = baidu_voice

    voice = module.BaiduVoice()

    assert config_path.exists()
    assert json.loads(config_path.read_text(encoding="utf-8"))["spd"] == voice.spd == 5
    assert isinstance(voice.client, _AipSpeech)
