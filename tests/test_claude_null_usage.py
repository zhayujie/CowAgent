"""Claude replies must survive a 200 response whose ``usage`` is JSON null.

``dict.get("usage", {})`` only defaults when the key is absent, so a null
``usage`` reached ``usage.get(...)`` and the AttributeError discarded a reply
that had already been parsed.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from models.claudeapi import claude_api_bot

MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.fixture
def bot(monkeypatch):
    response = MagicMock(status_code=200, text="")
    response.json.return_value = {
        "content": [{"type": "text", "text": "A cat"}], "stop_reason": "end_turn", "usage": None,
    }
    monkeypatch.setattr(claude_api_bot, "conf", lambda: {
        "model": "claude-sonnet-4-5", "claude_api_key": "k",
        "claude_api_base": "https://api.anthropic.com/v1",
    })
    monkeypatch.setattr(claude_api_bot.requests, "post", lambda *args, **kwargs: response)
    bot = claude_api_bot.ClaudeAPIBot.__new__(claude_api_bot.ClaudeAPIBot)
    bot.sessions = MagicMock()
    return bot


def _assert_zeroed(usage):
    assert (usage["prompt_tokens"], usage["completion_tokens"], usage["total_tokens"]) == (0, 0, 0)


def test_reply_text_null_usage(bot):
    result = bot.reply_text(SimpleNamespace(messages=MESSAGES, session_id="s"))

    assert result == {"total_tokens": 0, "completion_tokens": 0, "content": "A cat"}
    bot.sessions.clear_session.assert_not_called()


def test_call_vision_null_usage(bot):
    result = bot.call_vision("https://example.com/img.png", "describe")

    assert result.get("content") == "A cat", result
    _assert_zeroed(result["usage"])


def test_call_with_tools_null_usage(bot):
    result = bot.call_with_tools(MESSAGES, stream=False)

    assert "choices" in result, result
    assert result["choices"][0]["message"]["content"] == "A cat"
    _assert_zeroed(result["usage"])
