"""A scheduled Telegram reply falls back to the saved receiver chat."""
import asyncio
import threading

import pytest

from bridge.reply import Reply, ReplyType
from channel.telegram import telegram_channel as mod


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def test_send_uses_receiver_without_inbound_chat_id(loop):
    cls = mod.TelegramChannel.__wrapped__
    channel = cls.__new__(cls)
    channel._loop = loop
    channel._bot = object()
    sent = []

    async def fake_send(reply, chat_id, reply_to, progress=None):
        sent.append((reply.content, chat_id, reply_to))

    channel._async_send = fake_send

    channel.send(Reply(ReplyType.TEXT, "reminder"), {"receiver": "-10042"})

    assert sent == [("reminder", "-10042", None)]
