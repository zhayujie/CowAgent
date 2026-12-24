"""Gemini can fail a stream after the HTTP 200 has started.

The error comes as a ``data:`` chunk or as JSON spread over plain lines. The bot
must yield it as an error chunk; ignoring it ends the stream normally and the
agent keeps the cut-off text as its final reply.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.gemini import google_gemini_bot as gemini  # noqa: E402

ERROR = {
    "error": {
        "code": 503,
        "message": "The model is overloaded. Please try again later.",
        "status": "UNAVAILABLE",
        "details": ["try later"],
    }
}


class _FakeSSE:
    def __init__(self, lines):
        self._lines = lines

    def iter_lines(self):
        return iter(self._lines)


def _stream(lines):
    bot = gemini.GoogleGeminiBot.__new__(gemini.GoogleGeminiBot)
    return list(bot._handle_gemini_rest_stream_response(_FakeSSE(lines), "gemini-2.5-flash"))


def _data(parts):
    return b"data: " + json.dumps({"candidates": [{"content": {"parts": parts}}]}).encode()


@pytest.mark.parametrize("error_lines", [
    [b"data: " + json.dumps(ERROR).encode()],
    json.dumps(ERROR, indent=2).encode().split(b"\n"),
], ids=["data-chunk", "plain-lines"])
def test_mid_stream_error_is_surfaced(error_lines):
    chunks = _stream([
        _data([{"text": "Step 1: back up the"}, {"functionCall": {"name": "read", "args": {}}}]),
        b"",
        *error_lines,
    ])

    assert chunks[0]["choices"][0]["delta"]["content"] == "Step 1: back up the"
    # No tool call and no normal end after the error.
    assert chunks[1:] == [{
        "error": True,
        "message": "UNAVAILABLE: The model is overloaded. Please try again later.",
        "status_code": 503,
    }]


def test_undecodable_line_does_not_fail_the_stream():
    chunks = _stream([b"event: message", _data([{"text": "ok"}])])

    assert not any(c.get("error") for c in chunks)
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
