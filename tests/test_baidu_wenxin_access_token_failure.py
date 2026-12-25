# encoding:utf-8
"""Wenxin must answer with a real error when the access token cannot be obtained.

`reply_text()` returned ``{"content": 0, ...}`` when the OAuth call did not
yield an access token (wrong api key / secret key). `reply()` wrapped that
integer in an ERROR reply, and the channel skips any reply whose content is
falsy, so the user got no answer at all. The unanswered query also stayed in
the session and was re-sent with the next request.
"""
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.baidu.baidu_wenxin import BaiduWenxinBot
from models.baidu.baidu_wenxin_session import BaiduWenxinSession
from models.session_manager import SessionManager


def _bot(monkeypatch):
    bot = BaiduWenxinBot.__new__(BaiduWenxinBot)
    bot.prompt_enabled = False
    bot.sessions = SessionManager(BaiduWenxinSession, model="completions")
    # Same value get_access_token() returns when the OAuth response has no token.
    monkeypatch.setattr(bot, "get_access_token", lambda: "None")
    return bot


def _context(session_id="u1"):
    context = Context(ContextType.TEXT, "hello")
    context["session_id"] = session_id
    return context


def test_missing_access_token_returns_text_error(monkeypatch):
    reply = _bot(monkeypatch).reply("hello", _context())

    assert reply.type == ReplyType.ERROR
    assert isinstance(reply.content, str)
    assert reply.content


def test_missing_access_token_does_not_keep_the_query(monkeypatch):
    bot = _bot(monkeypatch)
    bot.reply("hello", _context())

    session = bot.sessions.build_session("u1")
    assert session.messages == []
