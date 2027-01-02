# encoding:utf-8
"""Extra replies, such as the answer of a second addressed teammate, are sent like the first one."""
from types import SimpleNamespace

import pytest

from agent.guest import contacts
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel import chat_channel as mod

IMAGE = "https://example.com/chart.png"


class _PassThroughPlugins:
    def emit_event(self, e_context):
        return e_context


@pytest.fixture
def channel(monkeypatch):
    monkeypatch.setattr(mod, "PluginManager", _PassThroughPlugins)
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(mod, "conf", lambda: {})
    ch = mod.ChatChannel.__new__(mod.ChatChannel)
    ch.NOT_SUPPORT_REPLYTYPE = []
    ch.sent = []
    ch.send = lambda reply, context: ch.sent.append(
        (reply.type, reply.content, getattr(reply, "text_content", None))
    )
    return ch


def test_extra_image_reply_sends_its_text_before_the_image(channel):
    primary = Reply(ReplyType.TEXT, "[Ann] Summary ready.")
    extra_image = Reply(ReplyType.IMAGE_URL, "file:///tmp/chart.png")
    extra_image.text_content = "Here is the Q4 chart."
    primary.extra_replies = [extra_image]

    context = Context(ContextType.TEXT, "hi", kwargs={"channel_type": "telegram"})
    channel._send_reply(context, primary)

    assert channel.sent == [
        (ReplyType.TEXT, "[Ann] Summary ready.", None),
        (ReplyType.TEXT, "Here is the Q4 chart.", None),
        (ReplyType.IMAGE_URL, "file:///tmp/chart.png", None),
    ]
    assert extra_image.text_content == "Here is the Q4 chart."


def test_extra_text_reply_extracts_inline_media(channel):
    primary = Reply(ReplyType.TEXT, "[Ann] Summary ready.")
    primary.extra_replies = [Reply(ReplyType.TEXT, f"[Bob] See ![chart]({IMAGE})")]

    context = Context(ContextType.TEXT, "hi", kwargs={"channel_type": "telegram"})
    channel._send_reply(context, primary)

    assert channel.sent == [
        (ReplyType.TEXT, "[Ann] Summary ready.", None),
        (ReplyType.TEXT, f"[Bob] See ![chart]({IMAGE})", None),
        (ReplyType.IMAGE_URL, IMAGE, None),
    ]


def test_extra_text_reply_skips_media_extraction_for_web_and_guests(channel):
    primary = Reply(ReplyType.TEXT, "[Ann] ok")
    primary.extra_replies = [Reply(ReplyType.TEXT, f"[Bob] ![chart]({IMAGE})")]

    channel._send_reply(Context(ContextType.TEXT, "hi", kwargs={"channel_type": "web"}), primary)
    assert channel.sent == [
        (ReplyType.TEXT, "[Ann] ok", None),
        (ReplyType.TEXT, f"[Bob] ![chart]({IMAGE})", None),
    ]

    channel.sent.clear()
    guest = SimpleNamespace(role=contacts.GUEST)
    channel._send_reply(
        Context(ContextType.TEXT, "hi", kwargs={"channel_type": "telegram", "access": guest}),
        primary,
    )
    assert channel.sent == [
        (ReplyType.TEXT, "[Ann] ok", None),
        (ReplyType.TEXT, f"[Bob] ![chart]({IMAGE})", None),
    ]


def test_extra_voice_reply_does_not_repeat_primary_voice_text(channel):
    primary = Reply(ReplyType.VOICE, "/tmp/ann.mp3")
    primary.extra_replies = [Reply(ReplyType.VOICE, "/tmp/bob.mp3")]

    context = Context(
        ContextType.TEXT,
        "hi",
        kwargs={"channel_type": "telegram", "voice_reply_text": "[Ann] spoken"},
    )
    channel._send_reply(context, primary)

    assert channel.sent == [
        (ReplyType.TEXT, "[Ann] spoken", None),
        (ReplyType.VOICE, "/tmp/ann.mp3", None),
        (ReplyType.VOICE, "/tmp/bob.mp3", None),
    ]
