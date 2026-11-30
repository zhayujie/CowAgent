"""A failed legacy /completions call has to reach the user with the apology.

``reply_text`` funnels every exception into ``_handle_legacy_error`` and returns
whatever dict it builds, and ``reply()`` unpacks all three keys unconditionally:

    total_tokens, completion_tokens, reply_content = (
        result["total_tokens"], result["completion_tokens"], result["content"])

The error dict omitted ``total_tokens``, so the mapped apology -- "我连接不到你的
网络" for a connection error, "提问太快啦" for a rate limit -- was replaced by an
uncaught ``KeyError``. Nothing above ``reply()`` wraps it (``ChatChannel._handle``
has no try around it, and ``_fail_callback`` only logs), so the user got no
reply at all instead of the apology, and the session still recorded the query.

Both sibling bots already carry ``total_tokens: 0`` in the same dict:
``models/claudeapi/claude_api_bot.py`` and ``models/baidu/baidu_wenxin.py``.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.context import Context, ContextType  # noqa: E402
from bridge.reply import ReplyType  # noqa: E402
from models.openai import open_ai_bot as module  # noqa: E402
from models.openai.openai_compat import (  # noqa: E402
    APIConnectionError, RateLimitError, Timeout,
)

KEYS_REPLY_UNPACKS = {"total_tokens", "completion_tokens", "content"}


def _bot(error=None, response=None):
    """A legacy OpenAIBot whose /completions call fails with *error*."""
    bot = module.OpenAIBot.__new__(module.OpenAIBot)
    bot.args = {"model": "text-davinci-003"}
    bot.sessions = MagicMock()
    bot.sessions.session_query.return_value = MagicMock(session_id="session-1")
    bot._http_client = MagicMock()
    if error is not None:
        bot._http_client.completions.side_effect = error
    else:
        bot._http_client.completions.return_value = response
    return bot


def _context():
    context = Context(ContextType.TEXT, "hi")
    context["session_id"] = "session-1"
    return context


def test_a_connection_error_reaches_the_user_instead_of_raising():
    bot = _bot(error=APIConnectionError("boom"))

    reply = bot.reply("hi", _context())

    assert reply is not None, "a failed call must still answer"
    assert reply.type == ReplyType.ERROR
    assert reply.content == "我连接不到你的网络"


def test_a_failed_call_reports_zero_tokens_rather_than_crashing():
    # reply() reads these three keys on every path; the error dict is one of them.
    result = _bot()._handle_legacy_error(APIConnectionError("boom"), MagicMock(), retry_count=0)

    assert KEYS_REPLY_UNPACKS <= set(result)
    assert result["total_tokens"] == 0
    assert result["completion_tokens"] == 0


@pytest.mark.parametrize("error", [
    RateLimitError("slow down"),
    Timeout("timed out"),
])
def test_a_retried_failure_keeps_the_same_keys(error):
    # RateLimitError and Timeout retry first, then answer -- the retry path
    # returns whatever reply_text returns, so it has to carry the keys too.
    bot = _bot(error=error)

    with patch.object(module, "time", MagicMock()):
        result = bot.reply_text(bot.sessions.session_query("hi", "session-1"))

    assert KEYS_REPLY_UNPACKS <= set(result)
    assert result["total_tokens"] == 0


def test_a_failure_after_the_last_retry_still_answers():
    bot = _bot(error=Timeout("timed out"))

    with patch.object(module, "time", MagicMock()):
        reply = bot.reply("hi", _context())

    assert reply.type == ReplyType.ERROR
    assert reply.content, "the apology must not be empty"


def test_a_successful_completion_is_untouched():
    bot = _bot(response={
        "choices": [{"text": " hello "}],
        "usage": {"total_tokens": 12, "completion_tokens": 4},
    })

    reply = bot.reply("hi", _context())

    assert reply.type == ReplyType.TEXT
    assert reply.content == "hello"
    bot.sessions.session_reply.assert_called_once()
