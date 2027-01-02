"""Discord server-channel answers reply to the message that asked.

``DiscordChannel._on_message`` records the asking message as
``discord_reply_to_msg_id`` (server channels only) and passes
``no_need_at=True`` because the answer is meant to use Discord's reply, but
``send`` never read that id: in a busy channel the answer came out as a plain
message that named no one.
"""
import asyncio
import threading
from types import SimpleNamespace

import pytest

from bridge.reply import Reply, ReplyType
from channel.discord.discord_channel import DiscordChannel


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def _discord(loop, sent, can_read_history=True):
    async def send(*args, **kwargs):
        sent.append((args, kwargs))

    ch = DiscordChannel.__wrapped__.__new__(DiscordChannel.__wrapped__)
    ch._loop = loop
    channel = SimpleNamespace(
        send=send,
        guild=SimpleNamespace(me=object()),
        permissions_for=lambda _me: SimpleNamespace(read_message_history=can_read_history),
    )
    ch._client = SimpleNamespace(get_channel=lambda _id: channel)
    return ch


def test_guild_answer_replies_to_the_question(loop):
    sent = []
    _discord(loop, sent).send(
        Reply(ReplyType.TEXT, "hello"),
        {"discord_channel_id": 10, "discord_reply_to_msg_id": 42},
    )

    assert len(sent) == 1
    args, kwargs = sent[0]
    assert args == ("hello",)
    ref = kwargs.get("reference")
    assert ref is not None, "the answer was not sent as a reply"
    assert ref.message_id == 42 and ref.channel_id == 10
    # A question deleted meanwhile must not make the answer fail.
    assert ref.fail_if_not_exists is False


def test_every_part_of_a_long_guild_answer_is_a_reply(loop):
    sent = []
    _discord(loop, sent).send(
        Reply(ReplyType.TEXT, "x\n" * 3000),
        {"discord_channel_id": 10, "discord_reply_to_msg_id": 42},
    )

    assert len(sent) > 1
    assert all(kwargs["reference"].message_id == 42 for _, kwargs in sent)


def test_dm_and_scheduled_push_are_plain_messages(loop):
    sent = []
    ch = _discord(loop, sent)
    ch.send(Reply(ReplyType.TEXT, "dm"), {"discord_channel_id": 10, "discord_reply_to_msg_id": None})
    ch.send(Reply(ReplyType.TEXT, "push"), {"receiver": "10"})

    assert [args for args, _ in sent] == [("dm",), ("push",)]
    assert all("reference" not in kwargs for _, kwargs in sent)


def test_without_history_permission_the_answer_is_a_plain_message(loop):
    sent = []
    _discord(loop, sent, can_read_history=False).send(
        Reply(ReplyType.TEXT, "hello"),
        {"discord_channel_id": 10, "discord_reply_to_msg_id": 42},
    )

    assert sent == [(("hello",), {})]
