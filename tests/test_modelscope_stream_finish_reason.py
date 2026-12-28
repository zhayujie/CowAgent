"""ModelScopeBot.call_with_tools(stream=True) must preserve tool calls and finish_reason.

OpenAI-compatible streams often put finish_reason on a chunk whose delta is
empty (``{"delta": {}, "finish_reason": "tool_calls"}``) or on the last
tool-call delta. Those chunks were skipped before finish_reason was read, so
the final chunk always said "stop" and the agent could not tell that a reply
or a tool call was cut off at the output token limit.
"""
import json

from config import conf
from models.modelscope import modelscope_bot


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
    monkeypatch.setitem(conf(), "modelscope_api_key", "k")
    monkeypatch.setitem(conf(), "modelscope_base_url", "https://example.test/v1")
    bot = modelscope_bot.ModelScopeBot()
    monkeypatch.setattr(modelscope_bot.requests, "post", lambda *a, **k: _StreamResponse(chunks))
    return list(bot.call_with_tools([{"role": "user", "content": "hi"}], stream=True, model="m"))


def _finish_reasons(monkeypatch, chunks):
    return [
        c["choices"][0].get("finish_reason")
        for c in _stream(monkeypatch, chunks)
        if c.get("choices") and c["choices"][0].get("finish_reason")
    ]


def _tool_delta(args, call_id=None, name=None):
    tc = {"index": 0, "function": {"arguments": args}}
    if call_id:
        tc["id"] = call_id
        tc["function"]["name"] = name
    return {"tool_calls": [tc]}


def test_finish_reason_on_empty_delta_chunk(monkeypatch):
    chunks = [
        {"choices": [{"delta": _tool_delta('{"path": "a"}', "call_1", "read"), "finish_reason": None}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ]
    assert _finish_reasons(monkeypatch, chunks)[-1] == "tool_calls"


def test_length_on_last_tool_call_delta(monkeypatch):
    chunks = [
        {"choices": [{"delta": _tool_delta('{"content": "abc', "call_1", "write"), "finish_reason": None}]},
        {"choices": [{"delta": _tool_delta('def}'), "finish_reason": "length"}]},
    ]
    assert _finish_reasons(monkeypatch, chunks)[-1] == "length"


def test_argument_deltas_stay_with_their_call_when_an_index_is_reused(monkeypatch):
    from test_tool_call_slots import _collect

    deltas = [
        _tool_delta("", "call_a", "ls"),
        _tool_delta('{"path":"docs"}'),
        _tool_delta('{"path":"docs/', "call_b", "read"),
        _tool_delta('notes.txt"}'),
    ]
    chunks = [{"choices": [{"delta": delta}]} for delta in deltas]
    chunks.append({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    calls = _collect(
        tc
        for chunk in _stream(monkeypatch, chunks)
        for choice in chunk.get("choices", [])
        for tc in choice.get("delta", {}).get("tool_calls", [])
    )
    assert [(c["id"], c["name"], c["arguments"]) for c in calls] == [
        ("call_a", "ls", '{"path":"docs"}'),
        ("call_b", "read", '{"path":"docs/notes.txt"}'),
    ]


def test_length_on_empty_delta_after_text(monkeypatch):
    chunks = [
        {"choices": [{"delta": {"content": "partial"}, "finish_reason": None}]},
        {"choices": [{"delta": {}, "finish_reason": "length"}]},
    ]
    assert _finish_reasons(monkeypatch, chunks)[-1] == "length"


def test_finish_reason_on_content_chunk_still_reported(monkeypatch):
    chunks = [
        {"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]},
    ]
    assert _finish_reasons(monkeypatch, chunks)[-1] == "stop"
