"""A question ModelScope never answered must not stay in the session.

When the request failed (429, 401, 5xx after retries, network error),
``reply()`` sent the error text back but left the user turn in the session.
The next message was then sent after it, so the model saw the old question
again (twice, if the user re-asked as the error text tells them to).
"""
import json

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from config import conf
from models.modelscope import modelscope_bot


class _Response:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _ok(text):
    return _Response({
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": {"total_tokens": 10, "completion_tokens": 3},
    })


def _ctx():
    context = Context(ContextType.TEXT, "")
    context["session_id"] = "s1"
    return context


def test_failed_request_is_not_resent_with_the_next_question(monkeypatch):
    monkeypatch.setitem(conf(), "modelscope_api_key", "k")
    monkeypatch.setitem(conf(), "modelscope_base_url", "https://example.test/v1")
    monkeypatch.setitem(conf(), "model", "Qwen/Qwen2.5-72B-Instruct")
    monkeypatch.setattr(modelscope_bot.time, "sleep", lambda s: None)
    bot = modelscope_bot.ModelScopeBot()

    responses = [_Response({"error": {"message": "unauthorized"}}, 401), _ok("4")]
    seen = []

    def post(url, json=None, **kwargs):
        seen.append([(m["role"], m["content"]) for m in json["messages"] if m["role"] != "system"])
        return responses.pop(0)

    monkeypatch.setattr(modelscope_bot.requests, "post", post)

    bot.reply("first question", _ctx())

    second = bot.reply("2+2?", _ctx())
    assert second.type == ReplyType.TEXT
    assert seen[-1] == [("user", "2+2?")]
    assert [m["role"] for m in bot.sessions.sessions["s1"].messages] == ["system", "user", "assistant"]
