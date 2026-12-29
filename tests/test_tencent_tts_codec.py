"""Tencent TTS has to save the audio in the format it names the file with.

TextToVoice answers wav unless the request sets ``Codec``, but the reply was
written to a ``.mp3`` file. Anything that trusts the extension then gets wav
bytes: ``any_to_mp3`` copies the file as is, and long_tts appends the pieces
of a long reply as mp3 frames, so the joined file is a run of wav files.
"""
import base64
import importlib
import sys
import types

from bridge.reply import ReplyType

_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "
_MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb"


class _Request:
    def __init__(self):
        self.Codec = None


class _TtsClient:
    requests = []

    def __init__(self, cred, region):
        pass

    def TextToVoice(self, req):
        _TtsClient.requests.append(req)
        # The API's documented default codec is wav.
        audio = _MP3 if req.Codec == "mp3" else _WAV
        return types.SimpleNamespace(Audio=base64.b64encode(audio).decode())


def _load(monkeypatch, tmp_path):
    tencentcloud = types.ModuleType("tencentcloud")
    common = types.ModuleType("tencentcloud.common")
    credential = types.ModuleType("tencentcloud.common.credential")
    credential.Credential = lambda *a, **kw: object()
    common.credential = credential
    asr = types.ModuleType("tencentcloud.asr")
    asr_v = types.ModuleType("tencentcloud.asr.v20190614")
    asr_v.asr_client = types.ModuleType("asr_client")
    asr_v.models = types.ModuleType("asr_models")
    tts = types.ModuleType("tencentcloud.tts")
    tts_v = types.ModuleType("tencentcloud.tts.v20190823")
    tts_v.tts_client = types.SimpleNamespace(TtsClient=_TtsClient)
    tts_v.models = types.SimpleNamespace(TextToVoiceRequest=_Request)
    for name, module in {
        "tencentcloud": tencentcloud,
        "tencentcloud.common": common,
        "tencentcloud.common.credential": credential,
        "tencentcloud.asr": asr,
        "tencentcloud.asr.v20190614": asr_v,
        "tencentcloud.tts": tts,
        "tencentcloud.tts.v20190823": tts_v,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "voice.tencent.tencent_voice", raising=False)
    module = importlib.import_module("voice.tencent.tencent_voice")
    monkeypatch.setattr(module, "TmpDir", lambda: types.SimpleNamespace(path=lambda: str(tmp_path) + "/"))
    voice = module.TencentVoice.__new__(module.TencentVoice)
    voice.secret_id, voice.secret_key, voice.voice_type = "id", "key", 1003
    return voice


def test_text_to_voice_saves_mp3_audio_in_the_mp3_file(monkeypatch, tmp_path):
    _TtsClient.requests.clear()
    voice = _load(monkeypatch, tmp_path)

    reply = voice.textToVoice("你好")

    assert reply.type == ReplyType.VOICE
    assert reply.content.endswith(".mp3")
    with open(reply.content, "rb") as f:
        assert f.read() == _MP3
