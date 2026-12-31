# encoding:utf-8
"""The role plugin works with every chat bot that keeps a session.

``Role.on_handle_context`` used to compare the bot type against a hard-coded
list that missed the bots added later -- DeepSeek, the default model's bot,
among them -- so a role command such as ``$设定扮演 <description>`` was
silently passed on to the model as an ordinary question instead of setting
the role.
"""

from unittest.mock import patch

import pytest

import plugins
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from common import const
from plugins import Event, EventAction, EventContext

plugins.instance.current_plugin_path = "./plugins/role"
from plugins.role import role as role_module  # noqa: E402

plugins.instance.current_plugin_path = None

Role = plugins.instance.plugins["ROLE"]


class FakeSessions:
    def __init__(self):
        self.system_prompts = {}

    def build_session(self, session_id, system_prompt=None):
        self.system_prompts[session_id] = system_prompt


class FakeBot:
    def __init__(self):
        self.sessions = FakeSessions()


def _run(content, bottype, agent=False):
    bot = FakeBot()

    class FakeBridge:
        def __init__(self, *args, **kwargs):
            pass

        def get_bot_type(self, bot_role):
            return bottype

        def get_bot(self, bot_role):
            return bot

    plugin = Role()
    context = Context(ContextType.TEXT, content)
    context["session_id"] = "s1"
    event = EventContext(Event.ON_HANDLE_CONTEXT, {"context": context, "reply": None})
    with patch.object(role_module, "conf", lambda: {"plugin_trigger_prefix": "$", "agent": agent}), \
            patch.object(role_module, "Bridge", FakeBridge):
        plugin.on_handle_context(event)
    return event, bot


@pytest.mark.parametrize("bottype", [
    const.DEEPSEEK, const.GEMINI, const.CLAUDEAPI, const.DOUBAO, const.MIMO,
    const.COWAGENT, const.CUSTOM, "custom:3f2a9c1b",
])
def test_custom_role_is_set_on_bots_with_sessions(bottype):
    event, bot = _run("$设定扮演 You are a pirate.", bottype)

    assert event.action == EventAction.BREAK_PASS
    assert event["reply"].type is ReplyType.INFO
    assert bot.sessions.system_prompts["s1"] == "You are a pirate."


def test_agent_mode_leaves_the_command_to_the_model():
    event, bot = _run("$设定扮演 You are a pirate.", const.DEEPSEEK, agent=True)

    assert event["reply"] is None
    assert bot.sessions.system_prompts == {}


def test_listed_bots_still_work():
    event, bot = _run("$设定扮演 You are a pirate.", const.OPENAI)

    assert bot.sessions.system_prompts["s1"] == "You are a pirate."


def test_bots_without_sessions_are_still_skipped():
    event, bot = _run("$设定扮演 You are a pirate.", "some-unknown-bot")

    assert event["reply"] is None
    assert bot.sessions.system_prompts == {}
