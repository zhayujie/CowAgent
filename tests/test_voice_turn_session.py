# encoding:utf-8
"""A voice message is answered in the conversation it was sent to.

Telegram's _on_message queues every turn under "tg_user_<id>" or
"tg_group_<id>", but its _compose_context derives the session from the raw ids.
_generate_reply composes the transcript a second time, so each voice turn ran in
a conversation of its own: it saw no history, and later text turns never saw it.
"""
from types import SimpleNamespace

import pytest

from bridge.context import ContextType
from bridge.reply import Reply, ReplyType
from channel import chat_channel as mod
from channel.telegram.telegram_channel import TelegramChannel


class _PassThroughPlugins:
    def emit_event(self, e_context):
        return e_context


@pytest.mark.parametrize("is_group, session_id", [(False, "tg_user_42"), (True, "tg_group_-100")])
def test_voice_transcript_keeps_the_session_it_was_queued_under(monkeypatch, is_group, session_id):
    answered = []
    monkeypatch.setattr(mod, "PluginManager", _PassThroughPlugins)
    monkeypatch.setattr(mod, "any_to_wav", lambda source, target: None)
    monkeypatch.setattr(
        mod.Channel, "build_voice_to_text", lambda self, path: Reply(ReplyType.TEXT, "what is my name?")
    )

    def build_reply_content(self, query, context=None):
        answered.append((query, context["session_id"]))
        return Reply(ReplyType.TEXT, "Ann")

    monkeypatch.setattr(mod.Channel, "build_reply_content", build_reply_content)
    # Skip __init__: it starts the consumer thread, which this test does not need.
    cls = TelegramChannel.__wrapped__
    channel = cls.__new__(cls)
    channel.channel_type = "telegram"
    msg = SimpleNamespace(
        is_group=is_group, from_user_id="42", other_user_id="-100" if is_group else "42", prepare=lambda: None
    )
    context = channel._compose_context(ContextType.VOICE, "/nonexistent/voice.ogg", isgroup=is_group, msg=msg)
    context["session_id"] = session_id

    channel._generate_reply(context)

    assert answered == [("what is my name?", session_id)]
