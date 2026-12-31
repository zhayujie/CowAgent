# encoding:utf-8
"""#reset and #resetall clear the sessions of every bot that keeps them.

Both commands used to compare the bot type against hard-coded lists that
missed bots added later, DeepSeek (the default model's bot) among them, and
answered "the current bot does not support resetting the session" even though
those bots have a session manager like the rest.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import config
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from common import const
from plugins import Event, EventContext

SESSION_ID = "web:u1"


def _load_godcmd():
    import plugins

    plugins.instance.current_plugin_path = "./plugins/godcmd"
    import plugins.godcmd.godcmd as godcmd_module

    plugins.instance.current_plugin_path = None
    return godcmd_module, plugins.instance.plugins["GODCMD"]


def _run(content, bottype, bot, tmp_path, monkeypatch):
    godcmd_module, Godcmd = _load_godcmd()

    class _Bridge:
        chat_bots = {}

        def __init__(self, *args, **kwargs):
            pass

        def get_bot_type(self, bot_role):
            return bottype

        def get_bot(self, bot_role):
            return bot

    monkeypatch.setattr(godcmd_module, "__file__", str(tmp_path / "godcmd.py"))
    monkeypatch.setattr(Godcmd, "path", str(tmp_path))
    (tmp_path / "config.json").write_text(
        '{"password": "secret", "admin_users": ["u1"]}', encoding="utf-8"
    )
    config.plugin_config.pop("godcmd", None)
    channel = MagicMock()
    try:
        # The bot's own sessions hold the conversation only when Agent mode is off.
        with patch.object(godcmd_module, "conf", lambda: {"clear_memory_commands": [], "agent": False}), \
                patch.object(godcmd_module, "Bridge", _Bridge):
            context = Context(ContextType.TEXT, content)
            context["session_id"] = SESSION_ID
            context["receiver"] = "u1"
            event = EventContext(
                Event.ON_HANDLE_CONTEXT,
                {"context": context, "reply": None, "channel": channel},
            )
            Godcmd().on_handle_context(event)
        return event["reply"], channel
    finally:
        config.plugin_config.pop("godcmd", None)


SESSION_BOT_TYPES = [
    const.DEEPSEEK,
    const.DOUBAO,
    const.MiniMax,
    const.MIMO,
    const.MOONSHOT,
    const.MODELSCOPE,
    "custom:my-provider",
]


@pytest.mark.parametrize("bottype", SESSION_BOT_TYPES)
def test_reset_clears_the_session_of_bots_with_sessions(bottype, tmp_path, monkeypatch):
    bot = SimpleNamespace(sessions=MagicMock())

    reply, channel = _run("#reset", bottype, bot, tmp_path, monkeypatch)

    assert reply.type == ReplyType.INFO
    bot.sessions.clear_session.assert_called_once_with(SESSION_ID)
    channel.cancel_session.assert_called_once()


@pytest.mark.parametrize("bottype", SESSION_BOT_TYPES)
def test_resetall_clears_every_session_of_bots_with_sessions(bottype, tmp_path, monkeypatch):
    bot = SimpleNamespace(sessions=MagicMock())

    reply, channel = _run("#resetall", bottype, bot, tmp_path, monkeypatch)

    assert reply.type == ReplyType.INFO
    bot.sessions.clear_all_session.assert_called_once_with()
    channel.cancel_all_session.assert_called_once_with()


def test_reset_still_refuses_a_bot_without_sessions(tmp_path, monkeypatch):
    reply, channel = _run("#reset", "no-session-bot", SimpleNamespace(), tmp_path, monkeypatch)

    assert reply.type == ReplyType.ERROR
    channel.cancel_session.assert_not_called()
