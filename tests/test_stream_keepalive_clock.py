"""The stream keep-alive deadline is a duration, so it must not read the wall clock."""

import time
from unittest.mock import patch

from models.deepseek.deepseek_bot import DeepSeekBot


class ForwardJumpClock:
    """Wall clock jumping hours forward after the first read; monotonic advancing a millisecond per read."""

    def __init__(self) -> None:
        self._wall = 1_000.0
        self._monotonic = 0.0
        self._reads = 0

    def time(self) -> float:
        self._reads += 1
        if self._reads > 1:
            self._wall += 10_000.0
        return self._wall

    def monotonic(self) -> float:
        self._monotonic += 0.001
        return self._monotonic

    def sleep(self, seconds: float) -> None:
        pass

    def __getattr__(self, name: str):
        return getattr(time, name)


class KeepAliveResponse:
    """A streaming response that only sends SSE keep-alive comments."""

    status_code = 200

    def iter_lines(self):
        yield b"::keep-alive"
        yield b"::keep-alive"

    def close(self) -> None:
        pass


def _handler():
    """A bot without the config bootstrap; only the streaming loop is exercised."""
    bot = object.__new__(DeepSeekBot)
    bot._build_headers = lambda: {}
    return bot


def test_a_forward_clock_jump_does_not_drop_a_live_stream() -> None:
    """A keep-alive-only stretch is bounded by `STREAM_KEEPALIVE_MAX_SECONDS`, an elapsed time.

    With `time.time()` a wall-clock correction makes the wait look expired, so a
    stream that the provider is still queueing is aborted with a 504 and the
    caller sees a failure where the connection was healthy.
    """
    clock = ForwardJumpClock()
    with patch("models.deepseek.deepseek_bot.requests.post", return_value=KeepAliveResponse()):
        with patch("models.deepseek.deepseek_bot.time", clock):
            chunks = list(_handler()._handle_stream_response({}))

    assert not any(chunk.get("error") for chunk in chunks), chunks
