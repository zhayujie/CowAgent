# encoding:utf-8

"""
Doubao speech recognition on Volcengine, for audio files.

Uses the same models and key as live transcription (see live_asr.py), but the
endpoint that recognises whole sentences: the live one loses words when audio
arrives faster than it was spoken.
"""

import threading
import wave

from bridge.reply import Reply, ReplyType
from common.deployment import is_mobile
from common.i18n import t as _t
from common.log import logger
from config import conf
from voice import webm_opus
from voice.deepseek.deepseek_voice import _convert_to_wav, _remove_quietly, _temp_path
from voice.live import BYTES_PER_MS, SAMPLE_RATE
from voice.voice import Voice
from voice.volcengine.live_asr import VolcengineTranscriber, configured_model, request_options, speech_key

FILE_URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"
PIECE_BYTES = 200 * BYTES_PER_MS
PCM = {"format": "pcm", "rate": SAMPLE_RATE, "bits": 16, "channel": 1}
OGG = {"format": "ogg", "codec": "opus", "rate": SAMPLE_RATE, "bits": 16, "channel": 1}


class _ConvertError(Exception):
    pass


def _pcm(path: str):
    """The samples of a WAV that needs no conversion, else None."""
    try:
        with wave.open(path, "rb") as f:
            if (f.getframerate(), f.getnchannels(), f.getsampwidth(), f.getcomptype()) == (SAMPLE_RATE, 1, 2, "NONE"):
                return f.readframes(f.getnframes())
    except (wave.Error, EOFError):
        pass
    return None


def _load(voice_file: str, temps: list) -> tuple:
    """The audio as the endpoint takes it, and what to declare it as."""
    pcm = _pcm(voice_file)
    if pcm is not None:
        return pcm, PCM
    ogg = voice_file if webm_opus.is_ogg_opus(voice_file) else ""
    if webm_opus.is_webm(voice_file):
        # Browser recordings: repack the Opus stream, which needs no ffmpeg.
        ogg = _temp_path(".ogg")
        temps.append(ogg)
        try:
            webm_opus.webm_to_ogg(voice_file, ogg)
        except Exception as e:
            logger.warning(f"[VolcengineVoice] webm remux failed, converting instead: {e}")
            ogg = ""
    if ogg:
        with open(ogg, "rb") as f:
            return f.read(), OGG
    wav = _temp_path(".wav")
    temps.append(wav)
    try:
        _convert_to_wav(voice_file, wav)
    except Exception as e:
        raise _ConvertError(str(e)) from e
    return _pcm(wav) or b"", PCM


def _recognise(data: bytes, audio: dict, key: str) -> str:
    options = request_options({})
    options.pop("enable_nonstream")
    options["enable_ddc"] = False
    connection = VolcengineTranscriber(FILE_URL, key, configured_model(), options, audio)
    try:
        connection.open()

        def send():
            try:
                for at in range(0, len(data), PIECE_BYTES):
                    connection.send(data[at:at + PIECE_BYTES])
                connection.finish()
            except Exception as e:
                # The reading side reports what went wrong.
                logger.debug(f"[VolcengineVoice] sending stopped: {e}")

        threading.Thread(target=send, name="volcengine-asr-send", daemon=True).start()
        finals, partial = [], ""
        for result in connection.results():
            if result.final:
                finals.append(result.text)
                partial = ""
            else:
                partial = result.text
        return "".join(finals) + partial
    finally:
        connection.close()


class VolcengineVoice(Voice):
    def voiceToText(self, voice_file):
        key = speech_key()
        if not key:
            logger.error("[VolcengineVoice] volcengine_speech_api_key is not configured")
            return Reply(ReplyType.ERROR, _t("未配置豆包语音 API Key", "Doubao Speech API key is not configured"))
        temps = []
        try:
            data, audio = _load(voice_file, temps)
            text = _recognise(data, audio, key) if data else ""
            if not text:
                return Reply(
                    ReplyType.ERROR,
                    _t("没有识别到说话内容，请再说一次", "No speech detected, please try again"),
                    no_speech=True,
                )
            logger.info(f"[VolcengineVoice] voiceToText text={text}")
            return Reply(ReplyType.TEXT, text)
        except _ConvertError as e:
            logger.error(f"[VolcengineVoice] can't convert {voice_file}: {e}")
            if is_mobile():
                return Reply(ReplyType.ERROR, _t("暂不支持识别该录音格式", "This recording format isn't supported"))
            return Reply(ReplyType.ERROR, _t(
                "无法转换该录音格式，请安装 ffmpeg 后重试",
                "Can't convert this recording, please install ffmpeg and try again",
            ))
        except Exception as e:
            logger.error(f"[VolcengineVoice] voiceToText failed: {e}")
            return Reply(ReplyType.ERROR, _t("语音识别失败，请稍后再试", "Speech recognition failed, please try again later"))
        finally:
            for path in temps:
                _remove_quietly(path)

    def textToVoice(self, text):
        return Reply(ReplyType.ERROR, _t("豆包语音暂不支持语音合成", "Speech synthesis is not supported here"))
