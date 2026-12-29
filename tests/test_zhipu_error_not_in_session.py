"""A question the API never answered must not stay in the ZhipuAI session.

When the request failed with a timeout, rate limit, API or connection error,
``reply()`` returned an ERROR reply but left the user turn in the session.
The next message was then sent after it, so the model saw the old question
again (twice, if the user re-asked as the error text tells them to).
"""
from types import SimpleNamespace as NS

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.session_manager import SessionManager
from models.zhipuai import zhipuai_bot
from models.zhipuai.zhipu_ai_session import ZhipuAISession


def _ok(text):
    return NS(
        usage=NS(total_tokens=10, completion_tokens=3),
        choices=[NS(message=NS(role="assistant", content=text))],
    )


def _bot(monkeypatch, results):
    monkeypatch.setattr(zhipuai_bot.time, "sleep", lambda s: None)
    seen = []

    def create(messages=None, **kwargs):
        seen.append([(m["role"], m["content"]) for m in messages if m["role"] != "system"])
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    bot = zhipuai_bot.ZHIPUAIBot.__new__(zhipuai_bot.ZHIPUAIBot)
    bot.args = {"model": "glm-4"}
    bot.client = NS(chat=NS(completions=NS(create=create)))
    bot.sessions = SessionManager(ZhipuAISession, model="glm-4")
    return bot, seen


def _ctx():
    context = Context(ContextType.TEXT, "")
    context["session_id"] = "s1"
    return context


def test_failed_request_is_not_resent_with_the_next_question(monkeypatch):
    bot, seen = _bot(monkeypatch, [Exception("Request timed out")] * 3 + [_ok("4")])

    first = bot.reply("first question", _ctx())
    assert first.type == ReplyType.ERROR

    second = bot.reply("2+2?", _ctx())
    assert second.type == ReplyType.TEXT
    assert seen[-1] == [("user", "2+2?")]
    assert [m["role"] for m in bot.sessions.sessions["s1"].messages] == ["system", "user", "assistant"]
