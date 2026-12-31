"""voice/azure/config.json must still load when it was saved with a UTF-8 BOM.

The file is meant to be edited by hand to pick the Azure voices. Windows
editors such as Notepad save it with a BOM, ``json.load`` then fails with
"Unexpected UTF-8 BOM", and ``AzureVoice.__init__`` swallows the error, so the
voice is left without ``config`` or ``speech_config`` and every later
speech-to-text or text-to-speech call fails with an ``AttributeError``.

The Azure SDK and ``langid`` are not in ``requirements.txt``, so both are
stubbed while the module under test is imported.
"""

import importlib
import json
import sys
import types

import pytest

SETTINGS = {
    "speech_synthesis_voice_name": "zh-CN-YunxiNeural",
    "auto_detect": False,
    "speech_recognition_language": "en-US",
}


class _SpeechConfig:
    def __init__(self, subscription=None, region=None):
        self.subscription = subscription
        self.region = region


@pytest.fixture
def azure_voice(monkeypatch, tmp_path):
    speech = types.ModuleType("azure.cognitiveservices.speech")
    speech.SpeechConfig = _SpeechConfig
    services = types.ModuleType("azure.cognitiveservices")
    services.speech = speech
    azure = types.ModuleType("azure")
    azure.cognitiveservices = services
    langid = types.ModuleType("langid")
    langid.classify = lambda text: ("zh", 0)
    for module in (azure, services, speech, langid):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.delitem(sys.modules, "voice.azure.azure_voice", raising=False)
    module = importlib.import_module("voice.azure.azure_voice")
    # The settings file lives next to the module; point it at tmp_path.
    monkeypatch.setattr(module, "__file__", str(tmp_path / "azure_voice.py"))
    yield module, tmp_path / "config.json"
    sys.modules.pop("voice.azure.azure_voice", None)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_the_hand_edited_settings_are_used(azure_voice, encoding):
    module, config_path = azure_voice
    config_path.write_text(json.dumps(SETTINGS), encoding=encoding)

    voice = module.AzureVoice()

    assert voice.config == SETTINGS
    assert voice.speech_config.speech_synthesis_voice_name == "zh-CN-YunxiNeural"
    assert voice.speech_config.speech_recognition_language == "en-US"


def test_a_missing_settings_file_is_still_created_with_the_defaults(azure_voice):
    module, config_path = azure_voice

    voice = module.AzureVoice()

    assert config_path.exists()
    assert voice.config == json.loads(config_path.read_text(encoding="utf-8"))
    assert voice.speech_config.speech_synthesis_voice_name == "zh-CN-XiaoxiaoNeural"
