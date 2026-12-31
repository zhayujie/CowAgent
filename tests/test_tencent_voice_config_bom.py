"""voice/tencent/config.json must still load when it was saved with a UTF-8 BOM.

The file is edited by hand to fill in the Tencent Cloud secret_id/secret_key
and the TTS voice_type. Windows editors such as Notepad save it with a BOM,
``json.load`` then fails with "Unexpected UTF-8 BOM", and
``TencentVoice._load_config`` only logs the error, so the voice is left
without credentials and every speech-to-text or text-to-speech call fails.

The Tencent Cloud SDK is not in ``requirements.txt``, so it is stubbed while
the module under test is imported.
"""

import importlib
import json
import sys
import types

import pytest

SETTINGS = {"voice_type": 101001, "secret_id": "my-id", "secret_key": "my-key"}


@pytest.fixture
def tencent_voice(monkeypatch, tmp_path):
    credential = types.ModuleType("tencentcloud.common.credential")
    asr_v = types.ModuleType("tencentcloud.asr.v20190614")
    asr_v.asr_client = types.ModuleType("asr_client")
    asr_v.models = types.ModuleType("asr_models")
    tts_v = types.ModuleType("tencentcloud.tts.v20190823")
    tts_v.tts_client = types.ModuleType("tts_client")
    tts_v.models = types.ModuleType("tts_models")
    common = types.ModuleType("tencentcloud.common")
    common.credential = credential
    for name, stub in {
        "tencentcloud": types.ModuleType("tencentcloud"),
        "tencentcloud.common": common,
        "tencentcloud.common.credential": credential,
        "tencentcloud.asr": types.ModuleType("tencentcloud.asr"),
        "tencentcloud.asr.v20190614": asr_v,
        "tencentcloud.tts": types.ModuleType("tencentcloud.tts"),
        "tencentcloud.tts.v20190823": tts_v,
    }.items():
        monkeypatch.setitem(sys.modules, name, stub)
    monkeypatch.delitem(sys.modules, "voice.tencent.tencent_voice", raising=False)
    module = importlib.import_module("voice.tencent.tencent_voice")
    # The settings file lives next to the module; point it at tmp_path.
    monkeypatch.setattr(module, "__file__", str(tmp_path / "tencent_voice.py"))
    yield module, tmp_path / "config.json"
    sys.modules.pop("voice.tencent.tencent_voice", None)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_the_hand_edited_settings_are_used(tencent_voice, encoding):
    module, config_path = tencent_voice
    config_path.write_text(json.dumps(SETTINGS), encoding=encoding)

    voice = module.TencentVoice()

    assert (voice.secret_id, voice.secret_key, voice.voice_type) == ("my-id", "my-key", 101001)


def test_a_missing_settings_file_keeps_the_default_voice(tencent_voice):
    module, _ = tencent_voice

    voice = module.TencentVoice()

    assert (voice.secret_id, voice.secret_key, voice.voice_type) == (None, None, 1003)
