# encoding:utf-8
"""A mid-stream ModelScope failure must reach the consumer as an error chunk."""

import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from models.modelscope import modelscope_bot
from models.modelscope.modelscope_bot import ModelScopeBot


def _dying_lines():
    yield b'data: {"choices": [{"delta": {"content": "partial"}}]}'
    raise OSError("connection reset by peer")


def test_mid_stream_failure_yields_error_chunk_after_partial_text():
    bot = ModelScopeBot.__new__(ModelScopeBot)
    bot.api_key, bot.base_url = "test-key", "http://localhost"
    session = MagicMock(messages=[{"role": "user", "content": "hi"}])
    response = MagicMock(status_code=200, text="")
    response.iter_lines.side_effect = _dying_lines
    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response):
        chunks = list(bot._handle_stream_response(session, {"model": "Qwen/Qwen3-8B"}))

    assert chunks[0]["choices"][0]["delta"]["content"] == "partial"
    errors = [c for c in chunks if c.get("error")]
    assert len(errors) == 1
    assert errors[0]["status_code"] == 500
    assert "connection reset by peer" in str(errors[0]["message"])

def _usage_trailer_lines():
    """An unsolicited usage stream: content, then a usage-only
    trailer whose choices list is present but empty."""
    yield b'data: {"choices": [{"delta": {"content": "the full answer"}}]}'
    yield b'data: {"usage": {"total_tokens": 42, "completion_tokens": 7}, "choices": []}'
    yield b'data: [DONE]'


def test_usage_trailer_does_not_discard_the_streamed_reply():
    """choices may be present but empty; indexing it lost the whole reply.

    `json_data.get("choices", [{}])[0]` only defaults when the key is missing, so
    the trailer raised IndexError. That escaped the JSONDecodeError handler and
    reached the outer catch-all, which replaced the finished answer with a canned
    "come back later" message and zeroed the usage it had just parsed.
    """
    bot = ModelScopeBot.__new__(ModelScopeBot)
    bot.api_key, bot.base_url = "test-key", "http://localhost"
    bot.args = {"model": "Qwen/Qwen3-8B"}
    session = MagicMock(messages=[{"role": "user", "content": "hi"}])
    response = MagicMock(status_code=200, text="")
    response.iter_lines.side_effect = _usage_trailer_lines
    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response):
        result = bot.reply_text_stream(session, args={"model": "Qwen/Qwen3-8B"})

    assert result["content"] == "the full answer"
    assert result["total_tokens"] == 42
    assert result["completion_tokens"] == 7


def _absent_choices_lines():
    """A chunk with no choices key at all must still be tolerated."""
    yield b'data: {"choices": [{"delta": {"content": "hi"}}]}'
    yield b'data: {"usage": {"total_tokens": 5, "completion_tokens": 1}}'
    yield b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}'
    yield b'data: [DONE]'


def test_a_chunk_without_a_choices_key_is_still_tolerated():
    bot = ModelScopeBot.__new__(ModelScopeBot)
    bot.api_key, bot.base_url = "test-key", "http://localhost"
    bot.args = {"model": "Qwen/Qwen3-8B"}
    session = MagicMock(messages=[{"role": "user", "content": "hi"}])
    response = MagicMock(status_code=200, text="")
    response.iter_lines.side_effect = _absent_choices_lines
    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response):
        result = bot.reply_text_stream(session, args={"model": "Qwen/Qwen3-8B"})

    assert result["content"] == "hi"
    assert result["total_tokens"] == 5


def _clear_proxy_env(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


def _mock_stream(monkeypatch, mode):
    _clear_proxy_env(monkeypatch)
    bot = ModelScopeBot.__new__(ModelScopeBot)
    bot.api_key, bot.base_url = "test-key", "http://localhost"
    session = MagicMock(messages=[{"role": "user", "content": "hi"}])
    response = MagicMock(status_code=200, text="")
    if mode == "http_error":
        response.status_code = 503
        response.text = "unavailable"
    elif mode == "stream_error_chunk":
        response.iter_lines.return_value = [b'data: {"error": "overloaded"}']
    elif mode == "keepalive_timeout":
        clock = MagicMock()
        clock.monotonic.side_effect = [0, modelscope_bot.STREAM_KEEPALIVE_MAX_SECONDS + 1]
        monkeypatch.setattr(modelscope_bot, "time", clock)
        response.iter_lines.return_value = [b": keep-alive"]
    elif mode == "read_error":
        response.iter_lines.side_effect = _dying_lines
    else:
        response.iter_lines.side_effect = _usage_trailer_lines
    monkeypatch.setattr(modelscope_bot.requests, "post", MagicMock(return_value=response))
    return bot, session, response


@pytest.mark.parametrize("mode", [
    "success", "http_error", "stream_error_chunk", "keepalive_timeout", "early_close", "read_error",
])
def test_handle_stream_response_closes_on_every_exit(monkeypatch, mode):
    bot, session, response = _mock_stream(monkeypatch, mode)
    stream = bot._handle_stream_response(session, {"model": "Qwen/Qwen3-8B"})

    if mode == "early_close":
        assert next(stream)["choices"][0]["delta"]["content"] == "the full answer"
        response.close.assert_not_called()
        stream.close()
    elif mode == "success":
        content, final_chunk = stream
        assert content["choices"][0]["delta"]["content"] == "the full answer"
        assert final_chunk["usage"] == {"total_tokens": 42, "completion_tokens": 7}
        assert final_chunk["choices"][0]["finish_reason"] == "stop"
    elif mode == "read_error":
        partial, error = stream
        assert partial["choices"][0]["delta"]["content"] == "partial"
        assert error == {"error": True, "status_code": 500, "message": "connection reset by peer"}
    else:
        error, = stream
        assert error["error"] is True
        assert error["status_code"] == {"http_error": 503, "stream_error_chunk": 500, "keepalive_timeout": 504}[mode]
        if mode == "stream_error_chunk":
            assert error["message"] == "overloaded"
    response.close.assert_called_once()


def test_handle_stream_response_stops_at_done(monkeypatch):
    read_past_done = False

    def lines():
        nonlocal read_past_done
        yield b'data: {"choices": [{"delta": {"content": "hi"}, "finish_reason": "length"}]}'
        yield b'data: {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}}'
        yield b"data: [DONE]"
        read_past_done = True
        yield b": late keep-alive"
        yield b'data: {"choices": [{"delta": {"content": "late"}}]}'

    bot, session, response = _mock_stream(monkeypatch, "success")
    response.iter_lines.side_effect = lines
    chunks = list(bot._handle_stream_response(session, {"model": "Qwen/Qwen3-8B"}))

    assert read_past_done is False
    content, final_chunk = chunks
    assert content["choices"][0]["delta"]["content"] == "hi"
    assert final_chunk["choices"][0]["delta"] == {}
    assert final_chunk["choices"][0]["finish_reason"] == "length"
    assert final_chunk["usage"] == {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}
    response.close.assert_called_once()


@pytest.mark.parametrize("mode", ["success", "http_error", "stream_error_chunk", "keepalive_timeout", "read_error"])
def test_reply_text_stream_closes_on_every_exit(monkeypatch, mode):
    bot, session, response = _mock_stream(monkeypatch, mode)
    result = bot.reply_text_stream(session, args={"model": "Qwen/Qwen3-8B"})

    if mode == "success":
        assert result == {"content": "the full answer", "total_tokens": 42, "completion_tokens": 7}
    elif mode == "http_error":
        assert result == {
            "total_tokens": 0,
            "completion_tokens": 0,
            "content": "提问太快啦，请休息一下再问我吧",
            "error": True,
            "status_code": 503,
        }
    elif mode == "stream_error_chunk":
        assert result == {
            "total_tokens": 0,
            "completion_tokens": 0,
            "content": "我现在有点累了，等会再来吧",
            "error": True,
            "status_code": 500,
        }
    elif mode == "keepalive_timeout":
        assert result["total_tokens"] == result["completion_tokens"] == 0
        assert "请求超时" in result["content"]
        assert "keep-alive" in result["content"]
    elif mode == "read_error":
        assert result == {
            "total_tokens": 0,
            "completion_tokens": 0,
            "content": "我现在有点累了，等会再来吧",
            "error": True,
            "status_code": 500,
        }
    response.close.assert_called_once()
