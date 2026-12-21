"""Plain replies translate both timeout aliases into a single HTTP option."""
from unittest.mock import Mock

import pytest

import config
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.chatgpt.chat_gpt_bot import ChatGPTBot
from models.openai.open_ai_bot import OpenAIBot


@pytest.mark.parametrize("bot_class, method", [
    (ChatGPTBot, "chat_completions"),
    (OpenAIBot, "completions"),
])
@pytest.mark.parametrize("configured, overrides, expected", [
    (None, None, None),
    (30, None, 30),
    (None, {"request_timeout": 30}, 30),
    (None, {"timeout": 30}, 30),
    (None, {"request_timeout": 30, "timeout": 60}, 30),
])
def test_plain_reply_preserves_session(monkeypatch, bot_class, method, configured, overrides, expected):
    settings = {"agent": False, "open_ai_api_type": "chat"}
    if configured is not None:
        settings["request_timeout"] = configured
    monkeypatch.setattr(config, "config", config.Config(settings))
    bot = bot_class()
    if overrides is not None:
        bot.args.pop("request_timeout", None)
        bot.args.pop("timeout", None)
        bot.args.update(overrides)
    request = Mock(return_value={
        "choices": [{"text": "ok", "message": {"content": "ok"}}],
        "usage": {"total_tokens": 4, "completion_tokens": 1},
    })
    monkeypatch.setattr(bot._http_client, method, request)
    session = bot.sessions.build_session("s")
    monkeypatch.setattr(session, "calc_tokens", lambda: 4)
    session.add_query("previous")
    session.add_reply("answer")
    context = Context(ContextType.TEXT, "next", {"session_id": "s"})

    reply = bot.reply(context.content, context)

    request.assert_called_once()
    kwargs = request.call_args[1]
    assert kwargs["timeout"] == expected
    assert "request_timeout" not in kwargs
    assert (reply.type, reply.content) == (ReplyType.TEXT, "ok")
    assert bot.sessions.sessions["s"] is session
    assert [m["content"] for m in session.messages[-4:]] == ["previous", "answer", "next", "ok"]
