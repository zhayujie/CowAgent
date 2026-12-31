# encoding:utf-8
"""Streaming text-only Claude responses must surface ``stop_reason`` as ``finish_reason``.

Without a final ``finish_reason`` chunk on ``message_delta``, ``agent_stream``
never sees ``stop_reason`` (including ``max_tokens`` truncation or ``refusal``)
and leaves ``stop_reason=None``.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class _FakeStreamResponse:
    status_code = 200
    text = ""

    def __init__(self, events):
        self._lines = [f"data: {json.dumps(e)}".encode() for e in events]

    def iter_lines(self):
        return iter(self._lines)

    def close(self):
        pass


def _stream(monkeypatch, events):
    from config import conf
    from models.claudeapi import claude_api_bot
    from models.claudeapi.claude_api_bot import ClaudeAPIBot

    monkeypatch.setitem(conf(), "claude_api_key", "test")
    monkeypatch.setitem(conf(), "proxy", "")
    monkeypatch.setattr(claude_api_bot.requests, "post",
                        lambda *a, **kw: _FakeStreamResponse(events))
    bot = ClaudeAPIBot.__new__(ClaudeAPIBot)
    return list(bot._handle_stream_response({"model": "claude-sonnet-4-6", "messages": []}))


@pytest.mark.parametrize("stop_reason", ["end_turn", "max_tokens", "refusal", "stop_sequence"])
def test_text_only_stream_emits_finish_reason(monkeypatch, stop_reason):
    chunks = _stream(monkeypatch, [
        {"type": "message_start", "message": {"usage": {"input_tokens": 10}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop_reason}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ])

    finish_chunks = [
        c for c in chunks
        if c.get("choices") and c["choices"][0].get("finish_reason") is not None
    ]
    assert len(finish_chunks) == 1
    assert finish_chunks[0]["choices"][0]["finish_reason"] == stop_reason
    assert finish_chunks[0]["choices"][0]["delta"] == {}


def test_tool_use_stream_keeps_finish_reason_on_tool_call_chunk(monkeypatch):
    chunks = _stream(monkeypatch, [
        {"type": "message_start", "message": {"usage": {"input_tokens": 10}}},
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "toolu_1", "name": "read", "input": {}}},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "input_json_delta", "partial_json": "{\"path\": \"a.txt\"}"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ])

    finish_chunks = [
        c for c in chunks
        if c.get("choices") and c["choices"][0].get("finish_reason") is not None
    ]
    assert len(finish_chunks) == 1
    assert finish_chunks[0]["choices"][0]["finish_reason"] == "tool_use"
    assert finish_chunks[0]["choices"][0]["delta"].get("tool_calls")


@pytest.mark.parametrize("stop_reason", ["tool_use", "max_tokens"])
def test_stream_uses_initial_tool_input_only_for_a_completed_call_without_deltas(monkeypatch, stop_reason):
    initial = {"path": "one.md", "limit": 2}
    chunks = _stream(monkeypatch, [
        {"type": "message_start", "message": {}},
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "toolu_1", "name": "read", "input": initial}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1,
         "content_block": {"type": "tool_use", "id": "toolu_2", "name": "read", "input": initial}},
        {"type": "content_block_delta", "index": 1,
         "delta": {"type": "input_json_delta", "partial_json": '{"path":"two.md"}'}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_delta", "delta": {"stop_reason": stop_reason}},
        {"type": "message_stop"},
    ])

    args = {call["id"]: call["function"]["arguments"] for chunk in chunks
            for choice in chunk["choices"] for call in choice["delta"].get("tool_calls", [])}
    assert json.loads(args["toolu_2"]) == {"path": "two.md"}
    if stop_reason == "tool_use":
        assert json.loads(args["toolu_1"]) == initial
    else:
        assert args["toolu_1"] == ""


def test_message_delta_without_stop_reason_emits_no_finish_reason_chunk(monkeypatch):
    chunks = _stream(monkeypatch, [
        {"type": "message_start", "message": {"usage": {"input_tokens": 10}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ])

    finish_chunks = [
        c for c in chunks
        if c.get("choices") and c["choices"][0].get("finish_reason") is not None
    ]
    assert finish_chunks == []
