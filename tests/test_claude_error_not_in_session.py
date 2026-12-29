"""A question Claude never answered must not stay in the session.

When the request failed (connection error, or rate limit after the retries),
``reply()`` returned an ERROR reply but left the user turn in the session, so
the next request sent the old question again in front of the new one.
"""
from unittest.mock import MagicMock

import requests

from bridge.reply import ReplyType
from models.claudeapi import claude_api_bot


class _Context:
    type = claude_api_bot.ContextType.TEXT

    def __init__(self, session_id):
        self._session_id = session_id

    def __getitem__(self, key):
        return self._session_id


def _answer():
    response = MagicMock(status_code=200, text="")
    response.json.return_value = {
        "content": [{"type": "text", "text": "4"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 12, "output_tokens": 1},
    }
    return response


def _rate_limited():
    return MagicMock(status_code=429, text='{"type":"error","error":{"type":"rate_limit_error"}}')


def _bot(monkeypatch, results):
    monkeypatch.setattr(claude_api_bot, "conf", lambda: {
        "model": "claude-sonnet-4-5", "claude_api_key": "k",
        "claude_api_base": "https://api.anthropic.com/v1",
    })
    monkeypatch.setattr(claude_api_bot.time, "sleep", lambda s: None)
    calls = []

    def _post(url, json=None, **kwargs):
        calls.append(json)
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(claude_api_bot.requests, "post", _post)
    return claude_api_bot.ClaudeAPIBot(), calls


def test_connection_error_is_not_resent_with_the_next_question(monkeypatch):
    bot, calls = _bot(monkeypatch, [requests.exceptions.ConnectionError("Connection refused"), _answer()])

    assert bot.reply("first question", _Context("c1")).type == ReplyType.ERROR
    reply = bot.reply("2+2?", _Context("c1"))

    assert reply.type == ReplyType.TEXT
    assert calls[-1]["messages"] == [{"role": "user", "content": "2+2?"}]


def test_rate_limit_is_not_resent_with_the_next_question(monkeypatch):
    bot, calls = _bot(monkeypatch, [_rate_limited()] * 3 + [_answer()])

    assert bot.reply("first question", _Context("c2")).type == ReplyType.ERROR
    reply = bot.reply("2+2?", _Context("c2"))

    assert reply.type == ReplyType.TEXT
    assert calls[-1]["messages"] == [{"role": "user", "content": "2+2?"}]
