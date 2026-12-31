# encoding:utf-8
"""The dungeon plugin works with every chat bot that keeps a session.

``Dungeon.on_handle_context`` compared the bot type against a list of the
OpenAI-style bots only, so with DeepSeek (the default model's bot) or any of
the other providers ``$开始冒险`` was passed on to the model as an ordinary
question and no game was started. The plugin only needs the bot's sessions.
"""

from unittest.mock import patch

import pytest

import plugins
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from common import const
from plugins import Event, EventAction, EventContext

plugins.instance.current_plugin_path = "./plugins/dungeon"
from plugins.dungeon import dungeon as dungeon_module  # noqa: E402

plugins.instance.current_plugin_path = None

Dungeon = plugins.instance.plugins["DUNGEON"]


class FakeSessions:
    def __init__(self):
        self.cleared = []

    def clear_session(self, session_id):
        self.cleared.append(session_id)


class FakeBot:
    def __init__(self):
        self.sessions = FakeSessions()


def _run(content, bottype):
    bot = FakeBot()

    class FakeBridge:
        def __init__(self, *args, **kwargs):
            pass

        def get_bot_type(self, bot_role):
            return bottype

        def get_bot(self, bot_role):
            return bot

    with patch.object(dungeon_module, "conf", lambda: {"plugin_trigger_prefix": "$"}), \
            patch.object(dungeon_module, "Bridge", FakeBridge):
        plugin = Dungeon()
        context = Context(ContextType.TEXT, content)
        context["session_id"] = "s1"
        event = EventContext(Event.ON_HANDLE_CONTEXT, {"context": context, "reply": None})
        plugin.on_handle_context(event)
    return event, bot


@pytest.mark.parametrize("bottype", [
    const.DEEPSEEK, const.QWEN_DASHSCOPE, const.ZHIPU_AI, const.MOONSHOT, const.MiniMax,
    const.GEMINI, const.CLAUDEAPI, const.DOUBAO, const.MIMO, const.BAIDU, const.QIANFAN,
    const.XUNFEI, const.MODELSCOPE, const.COWAGENT, const.CUSTOM, "custom:3f2a9c1b",
])
def test_game_starts_on_bots_with_sessions(bottype):
    event, bot = _run("$开始冒险 A quiet forest.", bottype)

    assert event.action == EventAction.BREAK_PASS
    assert event["reply"].type is ReplyType.INFO
    assert bot.sessions.cleared == ["s1"]


def test_listed_bots_still_work():
    event, bot = _run("$开始冒险 A quiet forest.", const.OPENAI)

    assert bot.sessions.cleared == ["s1"]


def test_bots_without_sessions_are_still_skipped():
    event, bot = _run("$开始冒险 A quiet forest.", "some-unknown-bot")

    assert event["reply"] is None
    assert bot.sessions.cleared == []
