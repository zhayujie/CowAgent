"""A question the legacy OpenAI completions API never answered must not stay in the session.

When every attempt failed (rate limit, timeout, connection error),
``reply()`` returned an ERROR reply but left the user turn in the session.
The next prompt was then built with it, so the model saw the old question
again (twice, if the user re-asked as the error text tells them to).
"""
import models.openai.open_ai_bot as open_ai_module
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.openai.open_ai_session import OpenAISession
from models.openai.openai_compat import Timeout
from models.session_manager import SessionManager


class _Client:
    def __init__(self, results):
        self.results = list(results)
        self.prompts = []

    def completions(self, prompt=None, **kwargs):
        self.prompts.append(prompt)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def _ok(text):
    return {
        "choices": [{"text": text}],
        "usage": {"total_tokens": 10, "completion_tokens": 3},
    }


def _ctx():
    context = Context(ContextType.TEXT, "")
    context["session_id"] = "s1"
    return context


def test_failed_request_is_not_resent_with_the_next_question(monkeypatch):
    monkeypatch.setattr(open_ai_module.time, "sleep", lambda s: None)
    bot = open_ai_module.OpenAIBot.__new__(open_ai_module.OpenAIBot)
    bot.args = {"model": "text-davinci-003"}
    bot.sessions = SessionManager(OpenAISession, model="text-davinci-003")
    bot._http_client = _Client([Timeout("t")] * 3 + [_ok("4")])

    first = bot.reply("first question", _ctx())
    assert first.type == ReplyType.ERROR

    second = bot.reply("2+2?", _ctx())
    assert second.type == ReplyType.TEXT
    assert "first question" not in bot._http_client.prompts[-1]
    assert [m["role"] for m in bot.sessions.sessions["s1"].messages] == ["system", "user", "assistant"]
