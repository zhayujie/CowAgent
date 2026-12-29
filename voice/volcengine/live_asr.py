# encoding:utf-8

"""
Live transcription with Doubao's streaming speech recognition on Volcengine.

Protocol: https://docs.volcengine.com/docs/doubao-voice/bidirectional-streaming-automatic-speech-recognition-websocket
Frames are binary: a 4-byte header, optional numbers, the payload size and the payload.
"""

import gzip
import json
import struct
import uuid
from typing import Callable, Iterator, Optional

from common.log import logger
from config import conf
from voice.live import SAMPLE_RATE, LiveError, Result, Transcriber

DEFAULT_MODEL = "volc.seedasr.sauc.duration"
# Answers while audio comes in, and recognises each finished sentence once more.
LIVE_URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
CONNECT_TIMEOUT = 8
# Hotwords share 100 tokens with the live pass; what goes beyond is ignored.
MAX_HOTWORDS = 40

_CONFIG, _AUDIO, _ERROR = 0x1, 0x2, 0xF
_LAST = 0x2
_RAW, _JSON = 0x0, 0x1


def speech_key() -> str:
    return (conf().get("volcengine_speech_api_key") or "").strip()


def configured_model() -> str:
    model = (conf().get("voice_to_text_model") or "").strip()
    return model if model.startswith("volc.") else DEFAULT_MODEL


def auth_headers(key: str) -> dict:
    """A key of the current console, or the older ``APP_ID:ACCESS_TOKEN`` pair."""
    app_id, colon, token = key.partition(":")
    if colon:
        return {"X-Api-App-Key": app_id.strip(), "X-Api-Access-Key": token.strip()}
    return {"X-Api-Key": key}


def frame(kind: int, payload: bytes, last: bool = False) -> bytes:
    encoding = _JSON if kind == _CONFIG else _RAW
    header = bytes([0x11, kind << 4 | (_LAST if last else 0), encoding << 4, 0])
    return header + struct.pack(">I", len(payload)) + payload


def parse(message: bytes) -> tuple:
    """The answer in a frame, and whether it is the last one."""
    if not isinstance(message, bytes) or len(message) < 8:
        raise LiveError("connection closed")
    kind, flags, packed = message[1] >> 4, message[1] & 0xF, message[2] & 0xF
    at = (message[0] & 0xF) * 4
    if kind == _ERROR:
        code, = struct.unpack_from(">I", message, at)
        body = message[at + 8:]
        text = (gzip.decompress(body) if packed else body).decode("utf-8", "replace")
        raise LiveError(f"{code}: {text}")
    if flags & 0x1:
        at += 4  # sequence number
    if flags & 0x4:
        at += 4  # event
    size, = struct.unpack_from(">I", message, at)
    body = message[at + 4:at + 4 + size]
    if packed:
        body = gzip.decompress(body)
    return json.loads(body or b"{}"), bool(flags & _LAST)


def request_options(hotwords: dict) -> dict:
    options = {
        "model_name": "bigmodel",
        "enable_itn": True,
        "enable_punc": True,
        "enable_ddc": bool(conf().get("voice_input_polish", True)),
        "show_utterances": True,
        "enable_nonstream": True,
    }
    if hotwords:
        words = [{"word": word} for word in list(hotwords)[:MAX_HOTWORDS]]
        options["corpus"] = {"context": json.dumps({"hotwords": words}, ensure_ascii=False)}
    return options


def factory(hotwords: dict) -> Optional[Callable[[], Transcriber]]:
    import websocket  # noqa: F401  an ImportError here leaves files to be recognised as before

    key = speech_key()
    if not key:
        return None
    model, options = configured_model(), request_options(hotwords)
    return lambda: VolcengineTranscriber(LIVE_URL, key, model, options)


class VolcengineTranscriber(Transcriber):
    def __init__(self, url: str, key: str, model: str, options: dict, audio: dict = None):
        self._url = url
        self._key = key
        self._model = model
        self._options = options
        self._audio = audio or {"format": "pcm", "rate": SAMPLE_RATE, "bits": 16, "channel": 1}
        self._ws = None
        self._closed = False

    def open(self) -> None:
        import certifi
        import websocket

        headers = {
            **auth_headers(self._key),
            "X-Api-Resource-Id": self._model,
            "X-Api-Request-Id": str(uuid.uuid4()),
            "X-Api-Sequence": "-1",
        }
        self._ws = websocket.create_connection(
            self._url,
            header=[f"{name}: {value}" for name, value in headers.items()],
            timeout=CONNECT_TIMEOUT,
            sslopt={"ca_certs": certifi.where()},
        )
        if self._closed:
            self._ws.close()
        self._ws.send_binary(frame(_CONFIG, json.dumps({
            "user": {"uid": uuid.uuid4().hex},
            "audio": self._audio,
            "request": self._options,
        }).encode("utf-8")))
        parse(self._ws.recv())

    def send(self, pcm: bytes) -> None:
        self._ws.send_binary(frame(_AUDIO, pcm))

    def finish(self) -> None:
        self._ws.send_binary(frame(_AUDIO, b"", last=True))

    def results(self) -> Iterator[Result]:
        from websocket import WebSocketTimeoutException

        finals = 0
        while True:
            try:
                message = self._ws.recv()
            except WebSocketTimeoutException:
                continue
            data, last = parse(message)
            # Every answer lists all sentences so far.
            sentences = (data.get("result") or {}).get("utterances") or []
            partial = ""
            for sentence in sentences[finals:]:
                text = (sentence.get("text") or "").strip()
                if sentence.get("definite") and not partial:
                    finals += 1
                    yield Result(text, True, sentence.get("end_time"))
                else:
                    partial += text
            if partial:
                yield Result(partial, False)
            if last:
                return

    def close(self) -> None:
        self._closed = True
        ws, self._ws = self._ws, None
        if ws:
            try:
                ws.close(timeout=1)
            except Exception as e:
                logger.debug(f"[VolcengineLive] close: {e}")
