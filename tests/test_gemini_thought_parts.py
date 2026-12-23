"""Gemini marks reasoning parts with ``thought: true``; they are not answer text."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.gemini import google_gemini_bot as gemini  # noqa: E402

THOUGHT = {"text": "The user greets me.", "thought": True}
ANSWER = {"text": "Hello!", "thoughtSignature": "sig"}
CALL = {"functionCall": {"id": "c1", "name": "read", "args": {}}, "thoughtSignature": "sig"}


class _Response:
    status_code = 200
    text = ""

    def __init__(self, parts, usage=None):
        self._body = {
            "candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}],
            "usageMetadata": usage,
        }

    def json(self):
        return self._body

    def iter_lines(self):
        yield b"data: " + json.dumps(self._body).encode()


@pytest.fixture
def bot():
    return gemini.GoogleGeminiBot.__new__(gemini.GoogleGeminiBot)


def _stream_deltas(bot, parts):
    chunks = list(bot._handle_gemini_rest_stream_response(_Response(parts), "gemini-2.5-flash"))
    return [chunk["choices"][0]["delta"] for chunk in chunks]


def _joined(deltas, key):
    return "".join(delta.get(key) or "" for delta in deltas)


def _vision(bot, monkeypatch, response):
    monkeypatch.setitem(gemini.conf(), "gemini_api_key", "test")
    monkeypatch.setattr(gemini.requests, "post", lambda *args, **kwargs: response)
    return bot.call_vision("data:image/png;base64,AAAA", "what is this?", model="gemini-2.5-flash")


def test_sync_response_keeps_thoughts_out_of_the_content(bot):
    result = bot._handle_gemini_rest_sync_response(_Response([THOUGHT, ANSWER]), "gemini-2.5-flash")

    message = result["choices"][0]["message"]
    assert message["content"] == "Hello!"
    assert message["reasoning_content"] == "The user greets me."


def test_stream_sends_thoughts_as_reasoning(bot):
    deltas = _stream_deltas(bot, [THOUGHT, ANSWER])

    assert _joined(deltas, "content") == "Hello!"
    assert _joined(deltas, "reasoning_content") == "The user greets me."


def test_stream_still_returns_every_raw_part_for_the_next_turn(bot):
    deltas = _stream_deltas(bot, [THOUGHT, CALL])

    assert _joined(deltas, "content") == ""
    raw_parts = [delta["_gemini_raw_parts"] for delta in deltas if "_gemini_raw_parts" in delta]
    assert raw_parts == [[THOUGHT, CALL]]


def test_vision_keeps_thoughts_out_of_the_content(bot, monkeypatch):
    result = _vision(bot, monkeypatch, _Response([THOUGHT, ANSWER], usage={}))

    assert result["content"] == "Hello!"


def test_vision_accepts_null_usage_metadata(bot, monkeypatch):
    result = _vision(bot, monkeypatch, _Response([ANSWER], usage=None))

    assert result["content"] == "Hello!"
    assert result["usage"] == {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
