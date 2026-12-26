# encoding:utf-8
"""A model answer without text is an error, and leaves nothing in the session.

A thinking model that spends its whole output budget on reasoning returns
``finish_reason: "length"``, a non-zero ``completion_tokens`` and no text. Saved
as a normal reply, that sent the user nothing and put an empty assistant turn
into every later request.
"""
import importlib
import sys
import types

import pytest

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.session_manager import SessionManager

BOTS = [
    ("models.chatgpt.chat_gpt_bot", "ChatGPTBot", "ChatGPTSession"),
    ("models.dashscope.dashscope_bot", "DashscopeBot", "DashscopeSession"),
    ("models.deepseek.deepseek_bot", "DeepSeekBot", "DeepSeekSession"),
    ("models.doubao.doubao_bot", "DoubaoBot", "DoubaoSession"),
    ("models.mimo.mimo_bot", "MimoBot", "MimoSession"),
    ("models.minimax.minimax_bot", "MinimaxBot", "MinimaxSession"),
    ("models.modelscope.modelscope_bot", "ModelScopeBot", "ModelScopeSession"),
    ("models.moonshot.moonshot_bot", "MoonshotBot", "MoonshotSession"),
    ("models.qianfan.qianfan_bot", "QianfanBot", "QianfanSession"),
    ("models.zhipuai.zhipuai_bot", "ZHIPUAIBot", "ZhipuAISession"),
]


@pytest.fixture(params=BOTS, ids=[name for _, name, _ in BOTS])
def bot(request, monkeypatch):
    module_name, bot_name, session_name = request.param
    if "dashscope" in module_name and "dashscope" not in sys.modules:
        try:
            import dashscope  # noqa: F401
        except ImportError:
            models = types.SimpleNamespace(qwen_turbo="", qwen_plus="", qwen_max="", bailian_v1="")
            fake = types.ModuleType("dashscope")
            fake.Generation = types.SimpleNamespace(Models=models)
            fake.MultiModalConversation = object
            monkeypatch.setitem(sys.modules, "dashscope", fake)
    module = importlib.import_module(module_name)
    monkeypatch.setattr(module, "conf", lambda: {})
    cls = getattr(module, bot_name)
    bot = cls.__new__(cls)
    bot.args = {"model": "m"}
    bot.sessions = SessionManager(getattr(module, session_name), model="m")
    bot.sent = []

    def reply_text(session, *args, **kwargs):
        bot.sent.append([m["content"] for m in session.messages if m["role"] != "system"])
        return {"total_tokens": 4116, "completion_tokens": 4096, "content": ""}

    bot.reply_text = reply_text
    return bot


def test_an_answer_without_text_is_an_error_and_not_kept(bot):
    context = Context(ContextType.TEXT, "first")
    context["session_id"] = "u1"

    reply = bot.reply("first", context)
    assert reply.type == ReplyType.ERROR
    assert reply.content

    bot.reply("second", context)
    assert bot.sent == [["first"], ["second"]]
