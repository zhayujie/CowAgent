"""A question the API never answered must not stay in the Qianfan session.

When the request failed (timeout, connection error, 401, 429, 5xx),
``reply()`` returned an ERROR reply but left the user turn in the session.
The next message was then sent after it, so the model saw the old question
again (twice, if the user re-asked as the error text tells them to).
"""
from unittest.mock import MagicMock

import requests

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from common import const
from models.qianfan import qianfan_bot
from models.qianfan.qianfan_session import QianfanSession
from models.session_manager import SessionManager


def _ok(text):
    res = MagicMock()
    res.status_code = 200
    res.json.return_value = {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"total_tokens": 10, "completion_tokens": 3},
    }
    return res


def _status(code):
    res = MagicMock()
    res.status_code = code
    res.json.return_value = {"error": {"message": "nope"}}
    return res


def _bot(monkeypatch, results):
    monkeypatch.setattr(qianfan_bot, "conf", lambda: {"qianfan_api_key": "k"})
    monkeypatch.setattr(qianfan_bot.time, "sleep", lambda s: None)
    seen = []

    def post(url, json=None, **kwargs):
        seen.append([(m["role"], m["content"]) for m in json["messages"] if m["role"] != "system"])
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(qianfan_bot.requests, "post", post)
    bot = qianfan_bot.QianfanBot.__new__(qianfan_bot.QianfanBot)
    bot.args = {"model": const.ERNIE_5_1, "temperature": 0.7, "top_p": 1.0}
    bot.sessions = SessionManager(QianfanSession, model=const.ERNIE_5_1)
    return bot, seen


def _ctx():
    context = Context(ContextType.TEXT, "")
    context["session_id"] = "s1"
    return context


def test_timed_out_question_is_not_resent_with_the_next_one(monkeypatch):
    bot, seen = _bot(monkeypatch, [requests.exceptions.Timeout("t")] * 3 + [_ok("4")])

    first = bot.reply("first question", _ctx())
    assert first.type == ReplyType.ERROR

    second = bot.reply("2+2?", _ctx())
    assert second.type == ReplyType.TEXT
    assert seen[-1] == [("user", "2+2?")]
    assert [m["role"] for m in bot.sessions.sessions["s1"].messages] == ["system", "user", "assistant"]


def test_rejected_question_is_not_resent_with_the_next_one(monkeypatch):
    bot, seen = _bot(monkeypatch, [_status(401), _ok("4")])

    first = bot.reply("first question", _ctx())
    assert first.type == ReplyType.ERROR

    bot.reply("2+2?", _ctx())
    assert seen[-1] == [("user", "2+2?")]
