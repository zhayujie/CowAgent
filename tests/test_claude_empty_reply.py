"""A Claude answer with no text must not leave an empty turn in the session.

When Claude declines a request it can answer 200 with ``stop_reason``
``"refusal"`` and no text blocks. ``reply()`` only checked ``total_tokens``,
which still counts the input, so it sent the user an empty text reply and
saved ``{"role": "assistant", "content": ""}``. The Messages API rejects an
empty non-final message, so every later request in that session failed.
"""
from unittest.mock import MagicMock

import pytest

from bridge.reply import ReplyType
from models.claudeapi import claude_api_bot


class _Context:
    type = claude_api_bot.ContextType.TEXT

    def __init__(self, session_id):
        self._session_id = session_id

    def __getitem__(self, key):
        return self._session_id


def _response(content, stop_reason, output_tokens):
    response = MagicMock(status_code=200, text="")
    response.json.return_value = {
        "content": content,
        "stop_reason": stop_reason,
        "usage": {"input_tokens": 12, "output_tokens": output_tokens},
    }
    return response


REFUSAL = _response([], "refusal", 0)
ANSWER = _response([{"type": "text", "text": "hi there"}], "end_turn", 3)


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(claude_api_bot, "conf", lambda: {
        "model": "claude-sonnet-4-5", "claude_api_key": "k",
        "claude_api_base": "https://api.anthropic.com/v1",
    })
    calls = []
    responses = []

    def _post(url, json=None, **kwargs):
        calls.append(json)
        return responses.pop(0)

    monkeypatch.setattr(claude_api_bot.requests, "post", _post)
    return calls, responses


def test_empty_answer_is_an_error_and_leaves_no_turn(api):
    calls, responses = api
    responses.append(REFUSAL)
    bot = claude_api_bot.ClaudeAPIBot()

    reply = bot.reply("hello", _Context("claude-refused"))

    assert reply.type == ReplyType.ERROR
    assert reply.content
    assert bot.sessions.build_session("claude-refused").messages == []


def test_next_request_after_an_empty_answer_has_no_empty_turn(api):
    calls, responses = api
    responses.extend([REFUSAL, ANSWER])
    bot = claude_api_bot.ClaudeAPIBot()
    bot.reply("hello", _Context("claude-next"))

    reply = bot.reply("hello again", _Context("claude-next"))

    assert reply.type == ReplyType.TEXT
    assert reply.content == "hi there"
    assert calls[1]["messages"] == [{"role": "user", "content": "hello again"}]
