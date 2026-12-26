"""LinkAI voice: Whisper ASR + multi-vendor TTS (OpenAI / Doubao / Baidu)
proxied via https://docs.link-ai.tech/platform/api/voice-speech."""
import datetime
import os
import random

import requests

from bridge.reply import Reply, ReplyType
from common.log import logger
from common.media_download import MAX_FILE_BYTES, MediaTooLargeError, save_response
from common.tmp_dir import TmpDir
from common.utils import apply_client_source, apply_cloud_user
from config import conf
from voice import audio_convert
from voice.voice import Voice


def _linkai_api_base():
    # A base copied with a trailing slash ("https://api.link-ai.tech/") would
    # build "//v1/audio/...", which the gateway answers with a 404.
    return (conf().get("linkai_api_base") or "https://api.link-ai.tech").strip().rstrip("/")


class LinkAIVoice(Voice):
    def __init__(self):
        pass

    def voiceToText(self, voice_file):
        logger.debug("[LinkVoice] voice file name={}".format(voice_file))
        try:
            url = _linkai_api_base() + "/v1/audio/transcriptions"
            headers = {"Authorization": "Bearer " + conf().get("linkai_api_key")}
            apply_client_source(headers)
            apply_cloud_user(headers)
            # Gateway routes ASR by `model` (whisper-1 / doubao / baidu). An
            # empty value means "use the gateway's default engine", so only
            # forward `model` when the user actually configured one.
            model = (conf().get("voice_to_text_model") or "").strip()
            # Some engines only accept amr/mp3/wav/m4a; WeChat voice notes arrive
            # as .silk/.slk, so normalise the extension before deciding.
            lower = voice_file.lower()
            if lower.endswith(".amr") or lower.endswith(".silk") or lower.endswith(".slk"):
                try:
                    mp3_file = os.path.splitext(voice_file)[0] + ".mp3"
                    audio_convert.any_to_mp3(voice_file, mp3_file)
                    voice_file = mp3_file
                except Exception as e:
                    logger.warning(f"[LinkVoice] voice file transfer failed, directly send voice file: {e}")
            data = {"model": model} if model else {}
            with open(voice_file, "rb") as file:
                res = requests.post(
                    url,
                    files={"file": file},
                    headers=headers,
                    data=data,
                    timeout=(5, 60),
                )
            if res.status_code != 200:
                msg = ""
                try:
                    msg = res.json().get("message", "")
                except Exception:
                    pass
                logger.error(f"[LinkVoice] voiceToText error, status_code={res.status_code}, msg={msg}")
                return Reply(ReplyType.ERROR, "抱歉，语音识别失败")
            text = res.json().get("text")
            # A gateway can answer 200 with a body that carries no transcript
            # (quota exhausted, engine-side soft failure). Shape the value
            # before handing it on: the ASR contract in this repo is TEXT only
            # for a string, ERROR otherwise (cf. openai_voice.py).
            if not isinstance(text, str):
                logger.error(f"[LinkVoice] voiceToText failed: text is not a string: {text!r}")
                return Reply(ReplyType.ERROR, "抱歉，语音识别失败")
            logger.info(f"[LinkVoice] voiceToText success, text={text}, file name={voice_file}")
            return Reply(ReplyType.TEXT, text)
        except Exception as e:
            logger.error(e)
            return Reply(ReplyType.ERROR, "抱歉，语音识别失败")

    def textToVoice(self, text):
        try:
            url = _linkai_api_base() + "/v1/audio/speech"
            headers = {"Authorization": "Bearer " + conf().get("linkai_api_key")}
            apply_client_source(headers)
            apply_cloud_user(headers)
            # Gateway routes by `model` (tts-1 / doubao / baidu) + `voice` from
            # that engine's catalog. `app_code` is optional workspace override.
            data = {
                "input": text,
                "voice": conf().get("tts_voice_id"),
                "app_code": conf().get("linkai_app_code"),
            }
            model = conf().get("text_to_voice_model")
            if model:
                data["model"] = model
            res = requests.post(url, headers=headers, json=data, timeout=(5, 120), stream=True)
            if res.status_code != 200:
                msg = ""
                try:
                    msg = res.json().get("message", "")
                except Exception:
                    pass
                logger.error(f"[LinkVoice] textToVoice error, status_code={res.status_code}, msg={msg}")
                res.close()
                return Reply(ReplyType.ERROR, "抱歉，语音合成失败")
            tmp_file_name = TmpDir().path() + datetime.datetime.now().strftime('%Y%m%d%H%M%S') + "%08x" % random.getrandbits(32) + ".mp3"
            try:
                save_response(res, tmp_file_name, MAX_FILE_BYTES)
            except MediaTooLargeError:
                logger.error(
                    f"[LinkVoice] textToVoice audio too large: over {MAX_FILE_BYTES} bytes"
                )
                return Reply(ReplyType.ERROR, "抱歉，语音合成失败")
            logger.info(f"[LinkVoice] textToVoice success, input={text}, voice_id={data.get('voice')}")
            return Reply(ReplyType.VOICE, tmp_file_name)
        except Exception as e:
            logger.error(e)
            return Reply(ReplyType.ERROR, "抱歉，语音合成失败")
