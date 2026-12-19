"""ModelScopeBot.reply_text_stream must ignore SSE chunks with `"usage": null`.

OpenAI-compatible streaming endpoints (including ModelScope when streaming with
usage reporting) emit `"usage": null` on intermediate content chunks before the
final usage-only chunk. Previously, `if "usage" in json_data:` called
`json_data["usage"].get(...)` without checking for `None`, raising
`AttributeError` and aborting the stream with the generic error fallback.
"""
import json

from config import conf
from models.modelscope import modelscope_bot


class _StreamResponse:
    def __init__(self, chunks, status_code=200):
        self.status_code = status_code
        self._lines = [f"data: {json.dumps(c)}".encode("utf-8") for c in chunks]
        self._lines.append(b"data: [DONE]")
        self.closed = False

    def iter_lines(self):
        return iter(self._lines)

    def close(self):
        self.closed = True


class _Session:
    messages = [{"role": "user", "content": "hi"}]


def _stream(monkeypatch, chunks):
    monkeypatch.setitem(conf(), "modelscope_api_key", "k")
    monkeypatch.setitem(conf(), "modelscope_base_url", "https://example.test/v1")
    bot = modelscope_bot.ModelScopeBot()
    resp = _StreamResponse(chunks)
    monkeypatch.setattr(modelscope_bot.requests, "post", lambda *a, **k: resp)
    return bot.reply_text_stream(_Session(), args={"model": "m"})


def test_reply_text_stream_handles_null_usage_before_final_usage(monkeypatch):
    chunks = [
        {
            "choices": [{"delta": {"content": "hello "}, "finish_reason": None}],
            "usage": None,
        },
        {
            "choices": [{"delta": {"content": "world"}, "finish_reason": "stop"}],
            "usage": None,
        },
        {
            "choices": [],
            "usage": {"total_tokens": 15, "completion_tokens": 5},
        },
    ]

    out = _stream(monkeypatch, chunks)

    assert out == {
        "total_tokens": 15,
        "completion_tokens": 5,
        "content": "hello world",
    }


def test_reply_text_stream_handles_all_null_usage_chunks(monkeypatch):
    chunks = [
        {
            "choices": [{"delta": {"content": "hello"}, "finish_reason": "stop"}],
            "usage": None,
        },
    ]

    out = _stream(monkeypatch, chunks)

    assert out == {
        "total_tokens": 0,
        "completion_tokens": 0,
        "content": "hello",
    }


def test_reply_text_stream_usage_dict_without_null_chunks(monkeypatch):
    chunks = [
        {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"total_tokens": 9, "completion_tokens": 2}},
    ]

    out = _stream(monkeypatch, chunks)

    assert out == {
        "total_tokens": 9,
        "completion_tokens": 2,
        "content": "ok",
    }
