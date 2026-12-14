"""Telegram send failures reach callers (chat_channel._send retry and scheduler
delivery) only when nothing was delivered: retrying re-sends the whole reply,
and a future timeout may still complete on the event loop."""
import asyncio
import concurrent.futures
import threading
from types import SimpleNamespace

import pytest

from bridge.reply import Reply, ReplyType
from channel.telegram import telegram_channel as telegram_mod
from channel.telegram.telegram_channel import TelegramChannel

LONG_TEXT = "x\n" * 3000  # splits into multiple chunks (4000-char cap)


class _Sender:
    """Records sends and raises on the ``fail_at``-th call (1-based)."""

    def __init__(self, fail_at):
        self.fail_at = fail_at
        self.sent = []

    async def __call__(self, *args, **kwargs):
        if len(self.sent) + 1 == self.fail_at:
            raise RuntimeError("chat not found")
        self.sent.append((args, kwargs))


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def _telegram(loop, sender):
    ch = TelegramChannel.__wrapped__.__new__(TelegramChannel.__wrapped__)
    ch._loop = loop
    ch._bot = SimpleNamespace(send_message=sender)
    return ch


def test_telegram_raises_when_nothing_went_out(loop):
    with pytest.raises(RuntimeError, match="chat not found"):
        _telegram(loop, _Sender(fail_at=1)).send(
            Reply(ReplyType.TEXT, "hi"), {"telegram_chat_id": 42}
        )


def test_telegram_does_not_raise_on_partial_reply(loop):
    sender = _Sender(fail_at=2)
    _telegram(loop, sender).send(
        Reply(ReplyType.TEXT, LONG_TEXT), {"telegram_chat_id": 42}
    )
    assert len(sender.sent) == 1


def test_telegram_does_not_raise_on_timeout(loop, monkeypatch):
    class _Pending:
        def result(self, timeout=None):
            raise concurrent.futures.TimeoutError()

    def schedule(coro, _loop):
        coro.close()
        return _Pending()

    monkeypatch.setattr(telegram_mod.asyncio, "run_coroutine_threadsafe", schedule)
    _telegram(loop, _Sender(fail_at=0)).send(
        Reply(ReplyType.TEXT, "hi"), {"telegram_chat_id": 42}
    )


def test_telegram_success_is_unchanged(loop):
    sender = _Sender(fail_at=0)
    _telegram(loop, sender).send(
        Reply(ReplyType.TEXT, "hi"), {"telegram_chat_id": 42}
    )
    assert len(sender.sent) == 1
