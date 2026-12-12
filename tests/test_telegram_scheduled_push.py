"""Telegram reminders carry the generic receiver, without an inbound message."""
from unittest.mock import Mock, patch

import pytest

from agent.task.origin import delivery_context
from bridge.reply import Reply, ReplyType
from channel.telegram.telegram_channel import TelegramChannel


@pytest.fixture
def channel():
    cls = TelegramChannel.__wrapped__
    instance = cls.__new__(cls)
    instance._loop = object()
    instance._bot = object()
    instance._async_send = Mock()
    return instance


@pytest.mark.parametrize("receiver", ["42", "-10042"])
def test_scheduled_push_uses_receiver(channel, receiver):
    ctx = delivery_context({"channel_type": "telegram", "receiver": receiver})
    reply = Reply(ReplyType.TEXT, "Meeting")
    with patch("asyncio.run_coroutine_threadsafe") as submit:
        channel.send(reply, ctx)

    channel._async_send.assert_called_once_with(reply, int(receiver), None)
    submit.assert_called_once_with(channel._async_send.return_value, channel._loop)


def test_inbound_reply_keeps_telegram_ids(channel):
    reply = Reply(ReplyType.TEXT, "Reply")
    with patch("asyncio.run_coroutine_threadsafe"):
        channel.send(reply, {"receiver": "42", "telegram_chat_id": -20, "telegram_reply_to_msg_id": 7})
    channel._async_send.assert_called_once_with(reply, -20, 7)


@pytest.mark.parametrize("ctx", [{}, {"receiver": ""}, {"receiver": "bad-id"}, {"receiver": "4_2"}])
def test_missing_or_invalid_target_is_not_a_success(channel, ctx):
    with pytest.raises(RuntimeError, match="chat"):
        channel.send(Reply(ReplyType.TEXT, "Meeting"), ctx)
    channel._async_send.assert_not_called()


def test_unavailable_bot_is_not_a_success(channel):
    channel._bot = None
    with pytest.raises(RuntimeError, match="ready"):
        channel.send(Reply(ReplyType.TEXT, "Meeting"), {"receiver": "42"})
    channel._async_send.assert_not_called()
