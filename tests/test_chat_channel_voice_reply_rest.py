# encoding:utf-8
"""A spoken answer keeps what the text-to-speech engine cannot say.

With voice replies on, the text reply is replaced by its audio. The images and
videos the text points to and the replies that follow it (the answers of other
addressed agents) have to be sent all the same.
"""
from types import SimpleNamespace

import pytest

from agent.guest import contacts
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel import chat_channel as mod

IMAGE = "https://example.com/chart.png"
ANSWER = f"Here is the chart: ![chart]({IMAGE})"


class _PassThroughPlugins:
    def emit_event(self, e_context):
        return e_context


@pytest.fixture
def channel(monkeypatch):
    monkeypatch.setattr(mod, "PluginManager", _PassThroughPlugins)
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(mod, "conf", lambda: {})
    monkeypatch.setattr(mod.Channel, "build_text_to_voice", lambda *args: Reply(ReplyType.VOICE, "/tmp/reply.mp3"))
    # Skip __init__: it starts the consumer thread, which this test does not need.
    ch = mod.ChatChannel.__new__(mod.ChatChannel)
    ch.NOT_SUPPORT_REPLYTYPE = []
    ch.sent = []
    ch.send = lambda reply, context: ch.sent.append((reply.type, reply.content))
    return ch


def _answer(channel, reply, **kwargs):
    context = Context(ContextType.TEXT, "hi", kwargs={"desire_rtype": ReplyType.VOICE, **kwargs})
    channel._send_reply(context, channel._decorate_reply(context, reply))
    return channel.sent


def test_image_in_a_spoken_answer_is_sent(channel):
    assert _answer(channel, Reply(ReplyType.TEXT, ANSWER), channel_type="telegram") == [
        (ReplyType.TEXT, ANSWER),
        (ReplyType.IMAGE_URL, IMAGE),
        (ReplyType.VOICE, "/tmp/reply.mp3"),
    ]


@pytest.mark.parametrize("kwargs", [
    {"channel_type": "feishu", "feishu_streamed": True},
    {"channel_type": "wechatcom_app"},
], ids=["streamed", "wechatcom"])
def test_image_is_sent_where_the_text_is_not_repeated(channel, kwargs):
    assert _answer(channel, Reply(ReplyType.TEXT, ANSWER), **kwargs) == [
        (ReplyType.IMAGE_URL, IMAGE),
        (ReplyType.VOICE, "/tmp/reply.mp3"),
    ]


def test_text_for_a_guest_names_no_files(channel):
    guest = SimpleNamespace(role=contacts.GUEST)
    assert _answer(channel, Reply(ReplyType.TEXT, ANSWER), channel_type="telegram", access=guest) == [
        (ReplyType.TEXT, ANSWER),
        (ReplyType.VOICE, "/tmp/reply.mp3"),
    ]


def test_answers_of_the_other_agents_follow_the_spoken_one(channel):
    reply = Reply(ReplyType.TEXT, "[Ann] yes")
    reply.extra_replies = [Reply(ReplyType.TEXT, "[Bob] no")]
    assert _answer(channel, reply, channel_type="telegram") == [
        (ReplyType.TEXT, "[Ann] yes"),
        (ReplyType.VOICE, "/tmp/reply.mp3"),
        (ReplyType.TEXT, "[Bob] no"),
    ]
