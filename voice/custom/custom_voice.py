# encoding:utf-8

"""
Custom (OpenAI-compatible) provider voice service.

Routes ASR/TTS through a user-created custom vendor (``custom_providers``,
see models/custom_provider.py). The vendor endpoint must be OpenAI-compatible:

- voiceToText: ``POST {api_base}/audio/transcriptions``
- textToVoice: ``POST {api_base}/audio/speech``

The vendor id is carried in ``voice_to_text`` / ``text_to_voice`` as
``custom:<id>`` (or legacy flat ``custom``). Unlike the built-in vendors
there is no default model — ``voice_to_text_model`` / ``text_to_voice_model``
must be set, otherwise an error Reply is returned.
"""
import datetime
import os
import random

import requests

from bridge.reply import Reply, ReplyType
from common.log import logger
from common.media_download import MAX_FILE_BYTES, MediaTooLargeError, save_response
from common.tmp_dir import TmpDir
from config import conf
from models.custom_provider import (
    _find_provider_by_id, get_custom_providers, parse_custom_bot_type, resolve_custom_headers,
)
from voice.voice import Voice

# Bound every outbound call. A vendor that stalls would otherwise leave the
# request waiting forever: nothing is raised, nothing is logged, the turn never
# finishes and the user never gets a reply. ASR uploads a file and TTS
# synthesises a clip, so this uses the longer read timeout that mimo and linkai
# also apply to the same two endpoints.
REQUEST_TIMEOUT = (5, 120)


class CustomVoice(Voice):
    # Used when the matching config key is empty. Custom vendors have no
    # defaults; subclasses for a known endpoint set them.
    DEFAULT_ASR_MODEL = ""
    DEFAULT_TTS_MODEL = ""
    DEFAULT_VOICE = "alloy"
    # The PCM an OpenAI-compatible gateway streams: 24 kHz, mono, 16-bit.
    STREAM_PCM_FORMAT = (24000, 1, 2)

    def __init__(self, voice_type: str):
        self.voice_type = voice_type

    def _resolve_credentials(self):
        """Return (api_key, api_base) for the configured custom vendor.

        ``custom:<id>`` looks the id up in ``custom_providers``; the legacy
        flat ``custom`` type reads ``custom_api_key`` / ``custom_api_base``.
        """
        _, custom_id = parse_custom_bot_type(self.voice_type)
        if custom_id:
            entry = _find_provider_by_id(get_custom_providers(), custom_id)
            if entry is None:
                raise ValueError(
                    f"custom provider '{self.voice_type}' not found in custom_providers"
                )
            return entry.get("api_key", ""), entry.get("api_base") or ""
        return conf().get("custom_api_key", ""), conf().get("custom_api_base") or ""

    def _extra_headers(self) -> dict:
        try:
            return resolve_custom_headers(self.voice_type)
        except Exception as e:
            logger.warning(f"[Custom] failed to resolve provider headers: {e}")
            return {}

    def voiceToText(self, voice_file):
        try:
            api_key, api_base = self._resolve_credentials()
            model = (conf().get("voice_to_text_model") or self.DEFAULT_ASR_MODEL).strip()
            if not api_base or not model:
                logger.error(
                    f"[Custom] voiceToText missing config: api_base={bool(api_base)}, "
                    f"voice_to_text_model={model!r}"
                )
                return Reply(ReplyType.ERROR, "我暂时还无法听清您的语音，请稍后再试吧~")
            url = f"{api_base.rstrip('/')}/audio/transcriptions"
            with open(voice_file, "rb") as f:
                response = requests.post(
                    url,
                    headers={"Authorization": "Bearer " + api_key, **self._extra_headers()},
                    files={"file": f},
                    data={"model": model},
                    timeout=REQUEST_TIMEOUT,
                )
            try:
                data = response.json()
            except ValueError:
                data = {"raw": response.text[:200]}
            if response.status_code != 200 or not isinstance(data, dict) or not isinstance(data.get("text"), str):
                logger.error(
                    f"[Custom] voiceToText failed: status={response.status_code}, resp={data}"
                )
                return Reply(ReplyType.ERROR, "我暂时还无法听清您的语音，请稍后再试吧~")
            logger.info(f"[Custom] voiceToText text={data['text']} model={model}")
            return Reply(ReplyType.TEXT, data["text"])
        except Exception as e:
            logger.error(f"[Custom] voiceToText exception: {e}", exc_info=True)
            return Reply(ReplyType.ERROR, "我暂时还无法听清您的语音，请稍后再试吧~")

    def _post_speech(self, text, response_format=None, streaming=False):
        """POST /audio/speech and return the open response."""
        api_key, api_base = self._resolve_credentials()
        model = (conf().get("text_to_voice_model") or self.DEFAULT_TTS_MODEL).strip()
        if not api_base or not model:
            raise ValueError(
                f"missing config: api_base={bool(api_base)}, text_to_voice_model={model!r}"
            )
        payload = {
            "model": model,
            "input": text,
            "voice": conf().get("tts_voice_id") or self.DEFAULT_VOICE,
        }
        # Optional: pin the audio container. Local OpenAI-compatible servers
        # (e.g. qwentts.cpp) stream raw PCM unless asked for a container, and
        # a headerless PCM file is unplayable once a channel forwards it.
        if response_format:
            payload["response_format"] = response_format
        if streaming:
            payload["stream_format"] = "audio"
        return requests.post(
            f"{api_base.rstrip('/')}/audio/speech",
            headers={
                "Authorization": "Bearer " + api_key,
                "Content-Type": "application/json",
                **self._extra_headers(),
            },
            json=payload,
            timeout=REQUEST_TIMEOUT,
            stream=True,
        )

    def textToVoiceStream(self, text):
        try:
            # A WAV header states the clip length, which is unknown until the
            # last sample, so a streamed clip is only ever raw PCM.
            response = self._post_speech(text, response_format="pcm", streaming=True)
        except Exception as e:
            logger.warning(f"[Custom] textToVoiceStream unavailable: {e}")
            return None
        mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if response.status_code != 200 or mime != "audio/pcm":
            logger.warning(
                f"[Custom] textToVoiceStream not streamed: status={response.status_code}, "
                f"content-type={mime!r}"
            )
            response.close()
            return None

        def chunks():
            try:
                yield from response.iter_content(4096)
            finally:
                response.close()

        return chunks()

    def textToVoice(self, text):
        try:
            response_format = (conf().get("text_to_voice_response_format") or "").strip()
            response = self._post_speech(text, response_format)
            if response.status_code != 200:
                logger.error(
                    f"[Custom] textToVoice failed: status={response.status_code}, "
                    f"resp={response.text[:200]}"
                )
                response.close()
                return Reply(ReplyType.ERROR, "遇到了一点小问题，请稍后再问我吧")
            file_name = TmpDir().path() + datetime.datetime.now().strftime("%Y%m%d%H%M%S") + str(random.randint(0, 1000)) + ".mp3"
            try:
                save_response(response, file_name, MAX_FILE_BYTES)
            except MediaTooLargeError:
                logger.error(
                    f"[Custom] textToVoice audio too large: over {MAX_FILE_BYTES} bytes"
                )
                return Reply(ReplyType.ERROR, "遇到了一点小问题，请稍后再问我吧")
            # Name the clip for the container it actually carries: an
            # OpenAI-compatible server may answer WAV while the request omitted
            # response_format, and channels forward this path as a file.
            try:
                with open(file_name, "rb") as fh:
                    head = fh.read(4)
                if head == b"RIFF":
                    wav_name = file_name[: -len(".mp3")] + ".wav"
                    os.replace(file_name, wav_name)
                    file_name = wav_name
            except OSError as relabel_error:
                logger.warning(f"[Custom] could not relabel audio file: {relabel_error}")
            logger.info("[Custom] textToVoice success")
            return Reply(ReplyType.VOICE, file_name)
        except ValueError as e:
            logger.error(f"[Custom] textToVoice {e}")
            return Reply(ReplyType.ERROR, "遇到了一点小问题，请稍后再问我吧")
        except Exception as e:
            logger.error(f"[Custom] textToVoice exception: {e}", exc_info=True)
            return Reply(ReplyType.ERROR, "遇到了一点小问题，请稍后再问我吧")
