# encoding:utf-8
"""MiniMax TTS via /v1/t2a_v2 (SSE stream, hex-encoded mp3 chunks)."""
import datetime
import json
import random
import requests

from bridge.reply import Reply, ReplyType
from common.log import logger
from common.media_download import MAX_FILE_BYTES
from common.tmp_dir import TmpDir
from config import conf
from voice.voice import Voice


class MinimaxVoice(Voice):
    def __init__(self):
        self.api_key = conf().get("minimax_api_key")
        # Mainland endpoint matches `sk-api-0-...` keys; override via
        # `minimax_api_base` for international (api.minimax.io) workspaces.
        self.api_base = (conf().get("minimax_api_base") or "https://api.minimaxi.com").rstrip("/")
        if self.api_base.endswith("/v1"):
            self.api_base = self.api_base[:-3]

    def voiceToText(self, voice_file):
        """MiniMax does not provide an ASR endpoint; raise NotImplementedError."""
        raise NotImplementedError("MiniMax voice-to-text is not supported")

    def textToVoice(self, text):
        response = None
        try:
            model = conf().get("text_to_voice_model") or "speech-2.8-hd"
            voice_id = conf().get("tts_voice_id") or "English_Graceful_Lady"

            url = f"{self.api_base}/v1/t2a_v2"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            }
            payload = {
                "model": model,
                "text": text,
                "stream": True,
                "voice_setting": {
                    "voice_id": voice_id,
                    "speed": 1,
                    "vol": 1,
                    "pitch": 0,
                },
                "audio_setting": {
                    "sample_rate": 32000,
                    "bitrate": 128000,
                    "format": "mp3",
                    "channel": 1,
                },
            }

            response = requests.post(url, headers=headers, json=payload, stream=True, timeout=60)
            response.raise_for_status()

            # MiniMax returns HTTP 200 even on errors; the error is in an event's base_resp.
            audio_chunks = []
            audio_size = 0
            event_count = 0
            completed = False
            saw_status = False
            for raw in response.iter_lines():
                if not raw:
                    continue
                event_count += 1
                line = raw.decode("utf-8") if isinstance(raw, bytes) else raw
                if not line.startswith("data:"):
                    continue
                json_str = line[5:].strip()
                if not json_str or json_str == "[DONE]":
                    continue
                try:
                    event_data = json.loads(json_str)
                except Exception:
                    continue
                base_resp = event_data.get("base_resp") or {}
                if base_resp.get("status_code") not in (None, 0):
                    logger.error(
                        f"[MINIMAX] TTS failed: status_code={base_resp.get('status_code')}, "
                        f"status_msg={base_resp.get('status_msg')}, model={model}, voice_id={voice_id}"
                    )
                    return Reply(ReplyType.ERROR, "语音合成失败")
                data = event_data.get("data") or {}
                status = data.get("status")
                if status is not None:
                    saw_status = True
                audio_hex = data.get("audio")
                if status == 2:
                    # The final frame may repeat the complete audio.
                    completed = True
                    if audio_chunks:
                        break
                if audio_hex:
                    try:
                        chunk = bytes.fromhex(audio_hex)
                    except Exception as e:
                        logger.warning(f"[MINIMAX] skip bad audio hex chunk: {e}")
                        if completed:
                            break
                        continue
                    # SSE frames, not one body, so the shared helpers do not apply.
                    audio_size += len(chunk)
                    if audio_size > MAX_FILE_BYTES:
                        logger.error(
                            f"[MINIMAX] textToVoice audio too large: over {MAX_FILE_BYTES} bytes, "
                            f"model={model}, voice_id={voice_id}"
                        )
                        return Reply(ReplyType.ERROR, "语音合成失败，音频超出大小限制")
                    audio_chunks.append(chunk)
                if completed:
                    break

            if not audio_chunks:
                ct = response.headers.get("Content-Type", "")
                logger.error(
                    f"[MINIMAX] TTS returned no audio data, model={model}, voice_id={voice_id}, "
                    f"url={url}, http={response.status_code}, content_type={ct!r}, events={event_count}"
                )
                return Reply(ReplyType.ERROR, "语音合成失败，未获取到音频数据")

            if saw_status and not completed:
                logger.error(f"[MINIMAX] TTS stream ended before final status, model={model}, voice_id={voice_id}")
                return Reply(ReplyType.ERROR, "语音合成失败")

            audio_data = b"".join(audio_chunks)
            file_name = TmpDir().path() + datetime.datetime.now().strftime("%Y%m%d%H%M%S") + "%08x" % random.getrandbits(32) + ".mp3"
            with open(file_name, "wb") as f:
                f.write(audio_data)

            logger.info(f"[MINIMAX] textToVoice success, file={file_name}")
            return Reply(ReplyType.VOICE, file_name)

        except Exception as e:
            logger.error(f"[MINIMAX] textToVoice error: {e}")
            return Reply(ReplyType.ERROR, "遇到了一点小问题，请稍后再试")

        finally:
            if response is not None:
                response.close()
