# encoding:utf-8

"""
Live transcription through a model API that passes the audio on to a provider:
``WS {api_base}/audio/transcriptions/stream``.

The client sends ``{"type": "start", "model", "hotwords", "polish"}``, waits for
``started``, then sends 16 kHz mono 16-bit PCM as binary messages and
``{"type": "finish"}``. ``result`` messages carry the text, ``finished`` or
``error`` ends the connection.
"""

import json
import re
from typing import Callable, Iterator, Optional

from common.log import logger
from config import conf
from voice.live import LiveError, Result, Transcriber

CONNECT_TIMEOUT = 8


def relay_factory(api_base: str, headers: dict, live_models: tuple,
                  hotwords: dict) -> Optional[Callable[[], Transcriber]]:
    """``live_models`` are the ones the API streams; without a configured model it picks its default."""
    import websocket  # noqa: F401  an ImportError here leaves files to be recognised as before

    # In auto mode a model is left over from another provider and says nothing about this one.
    model = (conf().get("voice_to_text_model") or "").strip() if conf().get("voice_to_text") else ""
    if model and model not in live_models:
        return None
    start = {"type": "start", "hotwords": hotwords, "polish": bool(conf().get("voice_input_polish", True))}
    if model:
        start["model"] = model
    url = re.sub(r"^http", "ws", api_base.rstrip("/")) + "/audio/transcriptions/stream"
    return lambda: RelayTranscriber(url, headers, start)


class RelayTranscriber(Transcriber):
    def __init__(self, url: str, headers: dict, start: dict):
        self._url = url
        self._headers = headers
        self._start = start
        self._ws = None
        self._closed = False

    def open(self) -> None:
        import certifi
        import websocket

        self._ws = websocket.create_connection(
            self._url,
            header=[f"{name}: {value}" for name, value in self._headers.items()],
            timeout=CONNECT_TIMEOUT,
            sslopt={"ca_certs": certifi.where()},
        )
        if self._closed:
            self._ws.close()
        self._ws.send(json.dumps(self._start, ensure_ascii=False))
        while self._message()["type"] != "started":
            pass

    def send(self, pcm: bytes) -> None:
        self._ws.send_binary(pcm)

    def finish(self) -> None:
        self._ws.send(json.dumps({"type": "finish"}))

    def results(self) -> Iterator[Result]:
        from websocket import WebSocketTimeoutException

        while True:
            try:
                message = self._message()
            except WebSocketTimeoutException:
                continue
            if message["type"] == "finished":
                return
            if message["type"] == "result":
                yield Result(message.get("text") or "", bool(message.get("final")), message.get("end_ms"))

    def close(self) -> None:
        self._closed = True
        ws, self._ws = self._ws, None
        if ws:
            try:
                ws.close(timeout=1)
            except Exception as e:
                logger.debug(f"[RelayLive] close: {e}")

    def _message(self) -> dict:
        ws = self._ws
        data = ws.recv() if ws else ""
        if not data:
            raise LiveError("connection closed")
        message = json.loads(data)
        if message.get("type") == "error":
            raise LiveError(f"{message.get('code')}: {message.get('message')}")
        return message
