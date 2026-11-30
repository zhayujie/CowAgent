"""A text part that fails mid-list must not make the channel repeat the rest.

``ChatChannel._send`` retries a raising ``send()`` from the first part. The
wechatmp text branch let a failure escape from the middle of its split loop, so
one rejected part (rate limit, transient 45009, a single oversize chunk) made
the retry re-deliver every part that had already reached the user — the reader
sees the opening paragraphs twice.

``weixin_channel._send_text`` documents the same rule and implements it: a
partial delivery is logged, only a total failure raises.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge.reply import Reply, ReplyType  # noqa: E402
from channel.wechatmp.common import MAX_UTF8_LEN  # noqa: E402
from channel.wechatmp.wechatmp_channel import WechatMPChannel  # noqa: E402
from common.utils import split_string_by_utf8_length  # noqa: E402

CHANNEL_CLS = WechatMPChannel.__wrapped__

LONG_TEXT = "".join(f"paragraph-{i:04d}-" + "x" * 500 + "\n" for i in range(8))
PARTS = split_string_by_utf8_length(LONG_TEXT, MAX_UTF8_LEN)
RECEIVER = "gh_receiver"


class _Sender:
    """Records delivered parts and fails the call numbers in ``fail_on``."""

    def __init__(self, fail_on=()):
        self.delivered = []
        self.attempts = 0
        self._fail_on = set(fail_on)

    def send_text(self, receiver, text):
        self.attempts += 1
        if self.attempts in self._fail_on:
            raise RuntimeError(f"wechatmp rejected part {self.attempts}")
        self.delivered.append(text)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    # The inter-part pause and the `_send` retry backoff are both real sleeps.
    monkeypatch.setattr("time.sleep", lambda *_: None)


def _channel(sender):
    channel = CHANNEL_CLS.__new__(CHANNEL_CLS)
    channel.passive_reply = False
    channel.NOT_SUPPORT_REPLYTYPE = []
    channel.client = type("Client", (), {"message": sender})()
    return channel


def test_the_fixture_text_really_splits_into_several_parts():
    assert len(PARTS) > 2


def test_a_failed_middle_part_does_not_repeat_the_parts_already_sent():
    sender = _Sender(fail_on={2})
    channel = _channel(sender)

    channel._send(Reply(ReplyType.TEXT, LONG_TEXT), {"receiver": RECEIVER})

    # The parts that already went out are not re-sent, and the tail after the
    # failure is still attempted. No retry: the send is attempted exactly once.
    assert sender.delivered == [PARTS[0], PARTS[2]]
    assert sender.attempts == len(PARTS)
    assert len(sender.delivered) == len(set(sender.delivered))


def test_the_remaining_parts_are_still_attempted_after_a_failure():
    sender = _Sender(fail_on={1})
    channel = _channel(sender)

    channel._send(Reply(ReplyType.TEXT, LONG_TEXT), {"receiver": RECEIVER})

    assert sender.delivered == PARTS[1:]


def test_a_total_failure_still_raises_so_the_retry_fires():
    # Nothing reached the user, so repeating the send cannot duplicate anything
    # and `ChatChannel._send` should do it.
    sender = _Sender(fail_on=set(range(1, len(PARTS) * 3 + 1)))
    channel = _channel(sender)

    total = len(PARTS)
    with pytest.raises(RuntimeError, match=f"{total}/{total} text part"):
        channel.send(Reply(ReplyType.TEXT, LONG_TEXT), {"receiver": RECEIVER})


def test_a_single_part_message_still_sends_as_one_piece():
    sender = _Sender()
    channel = _channel(sender)

    channel._send(Reply(ReplyType.TEXT, "short answer"), {"receiver": RECEIVER})

    assert sender.delivered == ["short answer"]


def test_a_delivered_long_message_is_unchanged():
    sender = _Sender()
    channel = _channel(sender)

    channel._send(Reply(ReplyType.TEXT, LONG_TEXT), {"receiver": RECEIVER})

    assert sender.delivered == PARTS
    assert sender.attempts == len(PARTS)
