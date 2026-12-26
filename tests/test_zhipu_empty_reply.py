# encoding:utf-8
"""ZhipuAI must not treat an answer without text as a normal reply.

When a thinking GLM model (glm-5.x, or glm-4.7 with thinking on) spends its
whole ``max_tokens`` budget on reasoning, the response has
``finish_reason: "length"``, a non-zero ``completion_tokens`` and an empty
``content``. ``reply()`` only looked at ``completion_tokens``, so it stored
``{"role": "assistant", "content": ""}`` in the session and returned an empty
TEXT reply, which the channel drops -- the user got no answer at all.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from types import SimpleNamespace as NS
from unittest.mock import MagicMock

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.session_manager import SessionManager
from models.zhipuai import zhipuai_bot
from models.zhipuai.zhipu_ai_session import ZhipuAISession


def _bot(monkeypatch, requests_seen):
    cfg = MagicMock()
    cfg.get = MagicMock(side_effect=lambda key, default=None: {
        "model": "glm-5.2",
    }.get(key, default))
    monkeypatch.setattr(zhipuai_bot, "conf", cfg)

    bot = zhipuai_bot.ZHIPUAIBot.__new__(zhipuai_bot.ZHIPUAIBot)
    bot.sessions = SessionManager(ZhipuAISession, model="glm-5.2")
    bot.args = {"model": "glm-5.2", "temperature": 0.9, "top_p": 0.7}

    def create(messages=None, **kwargs):
        # The bot passes session.messages itself; copy it before it is mutated.
        requests_seen.append(list(messages))
        return NS(
            choices=[NS(
                message=NS(role="assistant", content="", reasoning_content="Let me think..."),
                finish_reason="length",
            )],
            usage=NS(prompt_tokens=20, completion_tokens=4096, total_tokens=4116),
        )

    bot.client = NS(chat=NS(completions=NS(create=create)))
    return bot


def _context(session_id="u1"):
    context = Context(ContextType.TEXT, "hello")
    context["session_id"] = session_id
    return context


def test_empty_answer_is_an_error_reply(monkeypatch):
    reply = _bot(monkeypatch, []).reply("hello", _context())

    assert reply.type == ReplyType.ERROR
    assert reply.content


def test_empty_answer_is_not_kept_in_the_session(monkeypatch):
    seen = []
    bot = _bot(monkeypatch, seen)
    bot.reply("hello", _context())
    bot.reply("second question", _context())

    sent = [(m["role"], m["content"]) for m in seen[-1] if m["role"] != "system"]
    assert sent == [("user", "second question")]
