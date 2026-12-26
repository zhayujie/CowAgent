# encoding:utf-8
"""DashScope must not treat an answer without text as a normal reply.

When a thinking Qwen model (qwen3.7-plus, qwen3.8-max, ...) spends its whole
output budget on reasoning, the response has ``finish_reason: "length"``, a
non-zero ``output_tokens`` and an empty ``content``. ``reply()`` only looked
at ``completion_tokens``, so it stored ``{"role": "assistant", "content": ""}``
in the session and returned an empty TEXT reply, which the channel drops --
the user got no answer at all.
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if "dashscope" not in sys.modules:
    fake_dashscope = types.ModuleType("dashscope")
    fake_dashscope.Generation = types.SimpleNamespace(
        Models=types.SimpleNamespace(
            qwen_turbo="qwen-turbo",
            qwen_plus="qwen-plus",
            qwen_max="qwen-max",
            bailian_v1="qwen-bailian-v1",
        )
    )
    fake_dashscope.MultiModalConversation = object
    sys.modules["dashscope"] = fake_dashscope

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.dashscope import dashscope_bot


def _bot(monkeypatch, requests_seen):
    monkeypatch.setattr(dashscope_bot, "conf", lambda: {"model": "qwen3.7-plus", "dashscope_api_key": "k"})
    bot = dashscope_bot.DashscopeBot()

    def call(model, messages, **kwargs):
        requests_seen.append(list(messages))
        return types.SimpleNamespace(
            status_code=200,
            request_id="r1",
            output={
                "choices": [{
                    "finish_reason": "length",
                    "message": {"role": "assistant", "content": "", "reasoning_content": "Let me think..."},
                }]
            },
            usage={"input_tokens": 20, "output_tokens": 4096, "total_tokens": 4116},
        )

    monkeypatch.setattr(dashscope_bot, "MultiModalConversation", types.SimpleNamespace(call=call))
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
    assert sent == [("user", [{"text": "second question"}])]
