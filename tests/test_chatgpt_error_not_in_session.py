"""A question the API never answered must not stay in the ChatGPT session.

When every attempt failed (timeout, connection error, rate limit, 5xx),
``reply()`` returned an ERROR reply but left the user turn in the session.
The next message was then sent after it, so the model saw the old question
again (twice, if the user re-asked as the error text tells them to).
"""
import models.chatgpt.chat_gpt_bot as chatgpt_module
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.chatgpt.chat_gpt_session import ChatGPTSession
from models.openai.openai_compat import Timeout
from models.session_manager import SessionManager


class _Client:
    def __init__(self, results):
        self.results = list(results)
        self.seen = []

    def chat_completions(self, messages=None, **kwargs):
        self.seen.append([(m["role"], m["content"]) for m in messages if m["role"] != "system"])
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def _ok(text):
    return {
        "choices": [{"message": {"content": text}}],
        "usage": {"total_tokens": 10, "completion_tokens": 3},
    }


def _bot(monkeypatch, results):
    monkeypatch.setattr(chatgpt_module, "conf", lambda: {"model": "gpt-4o"})
    monkeypatch.setattr(chatgpt_module.time, "sleep", lambda s: None)
    bot = chatgpt_module.ChatGPTBot.__new__(chatgpt_module.ChatGPTBot)
    bot._bot_type = ""
    bot.args = {"model": "gpt-4o"}
    bot.sessions = SessionManager(ChatGPTSession, model="gpt-4o")
    bot._http_client = _Client(results)
    bot._use_responses_for_plain_calls = lambda: False
    return bot


def _ctx():
    context = Context(ContextType.TEXT, "")
    context["session_id"] = "s1"
    return context


def test_failed_request_is_not_resent_with_the_next_question(monkeypatch):
    bot = _bot(monkeypatch, [Timeout("t")] * 3 + [_ok("4")])

    first = bot.reply("first question", _ctx())
    assert first.type == ReplyType.ERROR

    second = bot.reply("2+2?", _ctx())
    assert second.type == ReplyType.TEXT
    assert bot._http_client.seen[-1] == [("user", "2+2?")]
    assert [m["role"] for m in bot.sessions.sessions["s1"].messages] == ["system", "user", "assistant"]
