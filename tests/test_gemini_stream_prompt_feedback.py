"""A Gemini REST stream whose prompt is blocked via promptFeedback must yield an error.

When Gemini blocks a prompt before generating any candidates, the SSE stream
carries a chunk with ``promptFeedback.blockReason`` and no ``candidates``.
Previously ``_handle_gemini_rest_stream_response`` only logged that chunk and
fell through to yielding an empty final chunk with ``finish_reason="stop"``,
which ``agent_stream`` treated as an empty response and retried.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.gemini import google_gemini_bot as gemini  # noqa: E402


class _Clock:
    def time(self):
        return 1000.0

    def monotonic(self):
        return 1000.0


class _FakeSSE:
    def __init__(self, payloads):
        self._payloads = payloads

    def iter_lines(self):
        for payload in self._payloads:
            yield b"data: " + payload


def _stream(monkeypatch, payloads):
    monkeypatch.setattr(gemini, "time", _Clock())
    bot = gemini.GoogleGeminiBot.__new__(gemini.GoogleGeminiBot)
    return list(bot._handle_gemini_rest_stream_response(_FakeSSE(payloads), "gemini-2.5-flash"))


def test_stream_prompt_blocked_yields_error_instead_of_empty_stop(monkeypatch):
    chunks = _stream(
        monkeypatch,
        [
            b'{"promptFeedback":{"blockReason":"SAFETY","safetyRatings":[{"category":"HARM_CATEGORY_DANGEROUS_CONTENT","probability":"HIGH"}]}}'
        ],
    )

    assert len(chunks) == 1
    err = chunks[0]
    assert err["error"] is True
    assert err["status_code"] == 400
    assert "SAFETY" in err["message"]
    assert err["safety_ratings"] == [
        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "probability": "HIGH"}
    ]


def test_stream_prompt_blocked_includes_block_reason_message(monkeypatch):
    chunks = _stream(
        monkeypatch,
        [
            b'{"promptFeedback":{"blockReason":"PROHIBITED_CONTENT","blockReasonMessage":"Blocked by policy"}}'
        ],
    )

    assert len(chunks) == 1
    err = chunks[0]
    assert err["error"] is True
    assert err["status_code"] == 400
    assert "PROHIBITED_CONTENT" in err["message"]
    assert "Blocked by policy" in err["message"]


def test_stream_prompt_feedback_without_block_reason_still_completes(monkeypatch):
    chunks = _stream(
        monkeypatch,
        [
            b'{"promptFeedback":{"safetyRatings":[]}}',
            b'{"candidates":[{"content":{"parts":[{"text":"ok"}]},"finishReason":"STOP"}]}',
        ],
    )

    assert not any(c.get("error") for c in chunks)
    texts = [
        c["choices"][0]["delta"].get("content", "")
        for c in chunks
        if c.get("choices")
    ]
    assert "".join(texts) == "ok"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"


def test_stream_block_reason_unspecified_is_not_treated_as_blocked(monkeypatch):
    chunks = _stream(
        monkeypatch,
        [
            b'{"promptFeedback":{"blockReason":"BLOCK_REASON_UNSPECIFIED"}}',
            b'{"candidates":[{"content":{"parts":[{"text":"ok"}]},"finishReason":"STOP"}]}',
        ],
    )

    assert not any(c.get("error") for c in chunks)
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
