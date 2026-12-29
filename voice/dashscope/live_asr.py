# encoding:utf-8

"""
Live transcription over DashScope's WebSocket API.

Talks to the socket directly instead of through the SDK, which the kernel
bundled with the mobile apps does not have.
Protocol: https://help.aliyun.com/zh/model-studio/qwen-asr-message-client-events
"""

import json
import re
import uuid
from typing import Callable, Iterator, Optional

from common.log import logger
from config import conf
from voice.live import SAMPLE_RATE, LiveError, Result, Transcriber

DEFAULT_MODEL = "qwen-audio-3.1-asr-flash-message"
DEFAULT_URL = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
CONNECT_TIMEOUT = 8
MAX_HOTWORDS = 200
MAX_STRONG_HOTWORDS = 50

# The model at times puts spaces between Chinese words.
_CHINESE_GAP_RE = re.compile(r"(?<=[\u3001-\u9fff\uff00-\uffef])\s+(?=[\u3001-\u9fff\uff00-\uffef])")

_LIVE_MODEL_RE = re.compile(r"^(qwen-audio-.*-asr-.*-(message|streaming)|fun-asr-.*realtime|paraformer-realtime)")


def is_live_model(model: str) -> bool:
    """Whether the model is served over the WebSocket API only."""
    return bool(_LIVE_MODEL_RE.match(model or ""))


def _url() -> str:
    base = (conf().get("dashscope_api_base") or "").strip().rstrip("/")
    if not base:
        return DEFAULT_URL
    base = re.sub(r"/(compatible-mode|api)/v1$", "", base)
    return re.sub(r"^http", "ws", base) + "/api-ws/v1/inference"


def _accepted(word: str) -> bool:
    """The API refuses longer words: 15 characters, or 7 words of plain ASCII."""
    return len(word.split()) <= 7 if word.isascii() else len(word) <= 15


def _vocabulary(hotwords: dict) -> dict:
    words, strong = {}, 0
    for word, weight in hotwords.items():
        if not _accepted(word) or len(words) >= MAX_HOTWORDS:
            continue
        if weight > 5:
            strong += 1
            if strong > MAX_STRONG_HOTWORDS:
                weight = 5
        words[word] = weight
    return words


def factory(hotwords: dict) -> Optional[Callable[[], Transcriber]]:
    import websocket  # noqa: F401  an ImportError here leaves files to be recognised as before

    api_key = (conf().get("dashscope_api_key") or "").strip()
    if not api_key:
        return None
    configured = (conf().get("voice_to_text_model") or "").strip()
    if configured and not is_live_model(configured) and conf().get("voice_to_text") == "dashscope":
        # The user picked a model that takes files only.
        return None
    model = configured if is_live_model(configured) else DEFAULT_MODEL
    parameters = {
        "format": "pcm",
        "sample_rate": SAMPLE_RATE,
    }
    if model.startswith("qwen-audio-"):
        parameters["vocabulary"] = _vocabulary(hotwords)
    if model.endswith("-message"):
        parameters["intermediate_result_enabled"] = True
        # The default, for far microphones, hardly ever ends a sentence, and only
        # the text of a finished one is corrected by hotwords and polishing.
        parameters["vad_model"] = "near_meeting_16k"
        parameters["disfluency_removal_enabled"] = bool(conf().get("voice_input_polish", True))
    return lambda: DashScopeTranscriber(_url(), api_key, model, parameters)


class DashScopeTranscriber(Transcriber):
    def __init__(self, url: str, api_key: str, model: str, parameters: dict):
        self._url = url
        self._api_key = api_key
        self._model = model
        self._parameters = parameters
        self._task_id = uuid.uuid4().hex
        self._ws = None
        self._closed = False

    def open(self) -> None:
        import certifi
        import websocket

        self._ws = websocket.create_connection(
            self._url,
            header=[f"Authorization: Bearer {self._api_key}"],
            timeout=CONNECT_TIMEOUT,
            # Python installs without root certificates of their own are common.
            sslopt={"ca_certs": certifi.where()},
        )
        if self._closed:
            self._ws.close()
        self._command("run-task", {
            "task_group": "audio",
            "task": "asr",
            "function": "recognition",
            "model": self._model,
            "parameters": self._parameters,
            "input": {},
        })
        while self._event(self._ws.recv())[0] != "task-started":
            pass

    def send(self, pcm: bytes) -> None:
        self._ws.send_binary(pcm)

    def finish(self) -> None:
        self._command("finish-task", {"input": {}})

    def results(self) -> Iterator[Result]:
        from websocket import WebSocketTimeoutException

        while True:
            try:
                message = self._ws.recv()
            except WebSocketTimeoutException:
                # Nothing is sent while nobody speaks.
                continue
            event, payload = self._event(message)
            if event == "task-finished":
                return
            sentence = (payload.get("output") or {}).get("sentence") or {}
            if event != "result-generated" or sentence.get("heartbeat"):
                continue
            text = _CHINESE_GAP_RE.sub("", (sentence.get("text") or "").strip())
            final = bool(sentence.get("sentence_end"))
            if text or final:
                yield Result(text, final, sentence.get("end_time") if final else None)

    def close(self) -> None:
        self._closed = True
        ws, self._ws = self._ws, None
        if ws:
            try:
                ws.close(timeout=1)
            except Exception as e:
                logger.debug(f"[DashScopeLive] close: {e}")

    def _command(self, action: str, payload: dict) -> None:
        self._ws.send(json.dumps({
            "header": {"action": action, "task_id": self._task_id, "streaming": "duplex"},
            "payload": payload,
        }))

    @staticmethod
    def _event(message):
        if not message:
            raise LiveError("connection closed")
        data = json.loads(message)
        header = data.get("header") or {}
        if header.get("event") == "task-failed":
            raise LiveError(f"{header.get('error_code')}: {header.get('error_message')}")
        return header.get("event"), data.get("payload") or {}
