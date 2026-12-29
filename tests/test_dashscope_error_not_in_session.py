"""A question the API never answered must not stay in the DashScope session.

When every attempt failed (non-200 status or an exception), ``reply()``
returned an ERROR reply but left the user turn in the session. The next
message was then sent after it, so the model saw the old question again
(twice, if the user re-asked as the error text tells them to).
"""
import sys
import types
from http import HTTPStatus

if "dashscope" not in sys.modules:
    try:
        import dashscope  # noqa: F401
    except ImportError:
        fake = types.ModuleType("dashscope")
        fake.Generation = types.SimpleNamespace(Models=types.SimpleNamespace(
            qwen_turbo="qwen-turbo", qwen_plus="qwen-plus", qwen_max="qwen-max", bailian_v1="qwen-bailian-v1",
        ))
        fake.MultiModalConversation = object
        sys.modules["dashscope"] = fake

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.dashscope import dashscope_bot as bot_module
from models.dashscope.dashscope_bot import DashscopeBot
from models.dashscope.dashscope_session import DashscopeSession
from models.session_manager import SessionManager


class _Failed:
    status_code = HTTPStatus.TOO_MANY_REQUESTS
    request_id = "r"
    code = "Throttling"
    message = "rate limited"


class _Ok:
    status_code = HTTPStatus.OK
    output = {"choices": [{"message": {"role": "assistant", "content": "4"}}]}
    usage = {"total_tokens": 10, "output_tokens": 3}


class _Client:
    def __init__(self, results):
        self.results = list(results)
        self.seen = []

    def call(self, model, messages=None, **kwargs):
        self.seen.append([(m["role"], m["content"]) for m in messages if m["role"] != "system"])
        return self.results.pop(0)


def _bot(monkeypatch, results):
    monkeypatch.setattr(bot_module, "conf", lambda: {"dashscope_api_key": "k"})
    monkeypatch.setattr(DashscopeBot, "_apply_base_url", staticmethod(lambda: None))
    monkeypatch.setattr(bot_module.dashscope, "api_key", None, raising=False)
    bot = DashscopeBot.__new__(DashscopeBot)
    bot.model_name = "qwen-plus"
    bot.client = _Client(results)
    bot.sessions = SessionManager(DashscopeSession, model="qwen-plus")
    return bot


def _ctx():
    context = Context(ContextType.TEXT, "")
    context["session_id"] = "s1"
    return context


def test_failed_request_is_not_resent_with_the_next_question(monkeypatch):
    bot = _bot(monkeypatch, [_Failed()] * 3 + [_Ok()])

    first = bot.reply("first question", _ctx())
    assert first.type == ReplyType.ERROR

    second = bot.reply("2+2?", _ctx())
    assert second.type == ReplyType.TEXT
    assert bot.client.seen[-1] == [("user", "2+2?")]
    assert [m["role"] for m in bot.sessions.sessions["s1"].messages] == ["system", "user", "assistant"]
