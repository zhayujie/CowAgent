"""voice/ali/config.json must still load when it was saved with a UTF-8 BOM.

The file is copied from ``config.json.template`` and edited by hand to fill
in the Aliyun app_key and endpoints. Windows editors such as Notepad save it
with a BOM, ``json.load`` then fails with "Unexpected UTF-8 BOM", and
``AliVoice.__init__`` swallows the error, so the voice is left without its
endpoints, app_key and token cache and every later speech-to-text or
text-to-speech call fails.
"""

import importlib
import json
import sys

import pytest

SETTINGS = {
    "api_url_text_to_voice": "https://nls-gateway-cn-shanghai.aliyuncs.com/stream/v1/tts",
    "api_url_voice_to_text": "https://nls-gateway.cn-shanghai.aliyuncs.com/stream/v1/asr",
    "app_key": "my-app-key",
    "access_key_id": "my-key-id",
    "access_key_secret": "my-key-secret",
}


@pytest.fixture
def ali_voice(monkeypatch, tmp_path):
    monkeypatch.delitem(sys.modules, "voice.ali.ali_voice", raising=False)
    module = importlib.import_module("voice.ali.ali_voice")
    # The settings file lives next to the module; point it at tmp_path.
    monkeypatch.setattr(module, "__file__", str(tmp_path / "ali_voice.py"))
    # Keep the qwen_* keys from the global config out of the way.
    monkeypatch.setattr(module, "conf", lambda: {})
    yield module, tmp_path / "config.json"
    sys.modules.pop("voice.ali.ali_voice", None)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_the_hand_edited_settings_are_used(ali_voice, encoding):
    module, config_path = ali_voice
    config_path.write_text(json.dumps(SETTINGS), encoding=encoding)

    voice = module.AliVoice()

    assert voice.app_key == "my-app-key"
    assert voice.api_url_text_to_voice == SETTINGS["api_url_text_to_voice"]
    assert voice.api_url_voice_to_text == SETTINGS["api_url_voice_to_text"]
    assert voice.access_key_id == "my-key-id"
    assert voice.access_key_secret == "my-key-secret"
    assert voice.token is None
