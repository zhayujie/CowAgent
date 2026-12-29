"""DoubaoBot.call_with_tools(stream=True) must not drop fields on reasoning chunks.

Doubao's streaming parser yielded ``reasoning_content`` and immediately hit
``continue``, skipping ``content``, ``tool_calls`` and ``finish_reason`` on the
same chunk. When a thinking model hit ``max_tokens`` during reasoning (sending
``finish_reason="length"`` on the last reasoning chunk) or combined reasoning
with content/tool calls, the final chunk reported ``finish_reason=None`` and
the co-located content or tool call was silently dropped.
"""
import json

from config import conf
from models.doubao import doubao_bot


class _StreamResponse:
    status_code = 200

    def __init__(self, chunks):
        self._lines = [f"data: {json.dumps(c)}".encode("utf-8") for c in chunks]
        self._lines.append(b"data: [DONE]")

    def iter_lines(self):
        return iter(self._lines)

    def close(self):
        pass


def _stream(monkeypatch, chunks):
    monkeypatch.setitem(conf(), "ark_api_key", "k")
    monkeypatch.setitem(conf(), "ark_base_url", "https://example.test/api/v3")
    bot = doubao_bot.DoubaoBot()
    monkeypatch.setattr(doubao_bot.requests, "post", lambda *a, **k: _StreamResponse(chunks))
    return list(bot.call_with_tools([{"role": "user", "content": "hi"}], stream=True, model="doubao-seed-2.1-pro"))


def _finish_reasons(out):
    return [
        c["choices"][0].get("finish_reason")
        for c in out
        if c.get("choices") and c["choices"][0].get("finish_reason")
    ]


def test_length_finish_reason_on_reasoning_chunk(monkeypatch):
    chunks = [
        {
            "choices": [{
                "delta": {"reasoning_content": "step 1", "content": None, "tool_calls": None},
                "finish_reason": None,
            }]
        },
        {
            "choices": [{
                "delta": {"reasoning_content": "step 2", "content": "", "tool_calls": None},
                "finish_reason": "length",
            }]
        },
    ]
    out = _stream(monkeypatch, chunks)
    reasoning = "".join(c["choices"][0]["delta"].get("reasoning_content", "") for c in out if c.get("choices"))
    assert reasoning == "step 1step 2"
    assert _finish_reasons(out) == ["length"]


def test_content_and_finish_reason_on_reasoning_chunk(monkeypatch):
    chunks = [
        {
            "choices": [{
                "delta": {"reasoning_content": "thought", "content": "answer"},
                "finish_reason": "stop",
            }]
        },
    ]
    out = _stream(monkeypatch, chunks)
    reasoning = "".join(c["choices"][0]["delta"].get("reasoning_content", "") for c in out if c.get("choices"))
    content = "".join(c["choices"][0]["delta"].get("content", "") for c in out if c.get("choices"))
    assert reasoning == "thought"
    assert content == "answer"
    assert _finish_reasons(out) == ["stop"]


def test_tool_call_and_finish_reason_on_reasoning_chunk(monkeypatch):
    tc = {"index": 0, "id": "call_1", "function": {"name": "read", "arguments": '{"path": "a"}'}}
    chunks = [
        {
            "choices": [{
                "delta": {"reasoning_content": "checking", "tool_calls": [tc]},
                "finish_reason": "tool_calls",
            }]
        },
    ]
    out = _stream(monkeypatch, chunks)
    tool_calls = [
        item
        for c in out
        if c.get("choices")
        for item in c["choices"][0]["delta"].get("tool_calls", [])
    ]
    assert tool_calls == [tc]
    assert _finish_reasons(out) == ["tool_calls"]


def test_finish_reason_on_null_delta_chunk(monkeypatch):
    chunks = [
        {"choices": [{"delta": {"reasoning_content": "plan"}, "finish_reason": None}]},
        {"choices": [{"delta": None, "finish_reason": "length"}]},
    ]
    out = _stream(monkeypatch, chunks)
    assert not any(c.get("error") for c in out)
    assert _finish_reasons(out) == ["length"]


def test_reasoning_followed_by_content_and_stop(monkeypatch):
    chunks = [
        {"choices": [{"delta": {"reasoning_content": "plan"}, "finish_reason": None}]},
        {"choices": [{"delta": {"content": "done"}, "finish_reason": None}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
    ]
    out = _stream(monkeypatch, chunks)
    reasoning = "".join(c["choices"][0]["delta"].get("reasoning_content", "") for c in out if c.get("choices"))
    content = "".join(c["choices"][0]["delta"].get("content", "") for c in out if c.get("choices"))
    assert reasoning == "plan"
    assert content == "done"
    assert _finish_reasons(out) == ["stop"]
