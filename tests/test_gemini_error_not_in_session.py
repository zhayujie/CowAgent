# encoding:utf-8
"""A failed Gemini call must not be remembered as the model's answer.

When the request failed (API error, empty candidate, exception), ``reply()``
returned an ERROR reply but also called ``session_reply(error_message, ...)``,
so ``{"role": "assistant", "content": "Failed to invoke [Gemini] api!"}`` was
stored in the conversation, together with the unanswered question, and sent
back to the model with every later request.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.chatgpt.chat_gpt_session import ChatGPTSession
from models.gemini import google_gemini_bot as gemini
from models.session_manager import SessionManager


def _bot(monkeypatch, responses):
    monkeypatch.setattr(gemini, "conf", lambda: {"model": "gemini-2.5-flash"})
    bot = gemini.GoogleGeminiBot.__new__(gemini.GoogleGeminiBot)
    bot.sessions = SessionManager(ChatGPTSession, model="gemini-2.5-flash")
    seen = []

    def call_with_tools(messages, tools=None, stream=False, **kwargs):
        seen.append([(m["role"], m["content"]) for m in messages if m["role"] != "system"])
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    bot.call_with_tools = call_with_tools
    return bot, seen


def _context(session_id="u1"):
    context = Context(ContextType.TEXT, "hello")
    context["session_id"] = session_id
    return context


def _answer(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}


@pytest.mark.parametrize("failure", [
    {"error": True, "message": "Gemini API error: 503 - overloaded"},
    _answer(""),
    RuntimeError("connection reset"),
], ids=["api-error", "empty-candidate", "exception"])
def test_failed_call_is_not_kept_in_the_session(monkeypatch, failure):
    bot, seen = _bot(monkeypatch, [failure, _answer("fine")])

    first = bot.reply("hello", _context())
    assert first.type == ReplyType.ERROR

    bot.reply("second question", _context())
    assert seen[-1] == [("user", "second question")]
