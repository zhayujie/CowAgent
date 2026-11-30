"""A rejected text part must not make the retry repeat the parts already sent.

``ChatChannel._send`` retries a raising ``send()`` from the first part, and
wechatpy raises on a non-zero errcode, so one rejected part of a split answer
used to escape the loop, re-deliver everything before it and drop the tail.
"""

import pytest

from bridge.reply import Reply, ReplyType
from channel.wechatcom import wechatcomapp_channel

RECEIVER = "user-1"
PARTS = ["AAAAA-0001", "BBBBB-0002", "CCCCC-0003"]
TEXT = "".join(PARTS)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    # The inter-part pause and the `_send` retry backoff are both real sleeps.
    monkeypatch.setattr("time.sleep", lambda *_: None)
    monkeypatch.setattr(wechatcomapp_channel, "MAX_UTF8_LEN", 10)


class _Message:
    def __init__(self, channel, fail_on):
        self._channel = channel
        self._fail_on = set(fail_on)

    def send_text(self, agent_id, receiver, text):
        self._channel.attempts.append(text)
        if text in self._fail_on:
            # wechatpy raises on a non-zero errcode; the bubble never appeared.
            raise RuntimeError(f"errcode 45009: {text}")
        self._channel.delivered.append(text)


class _Client:
    def __init__(self, channel, fail_on):
        self.message = _Message(channel, fail_on)


def _channel(fail_on=()):
    """A channel whose sends are recorded instead of delivered."""
    cls = wechatcomapp_channel.WechatComAppChannel.__wrapped__
    ch = cls.__new__(cls)
    ch.agent_id = "agent-1"
    ch.attempts = []
    ch.delivered = []
    ch.client = _Client(ch, fail_on)
    return ch


def test_split_text_really_becomes_three_parts():
    """Control: the fixture text splits the way the tests below assume."""
    ch = _channel()
    ch.send(Reply(ReplyType.TEXT, TEXT), {"receiver": RECEIVER})
    assert ch.delivered == PARTS


def test_a_failed_middle_part_does_not_repeat_the_parts_already_sent():
    ch = _channel(fail_on={PARTS[1]})

    # `_send` is the path the bridge and the scheduler use: it retries twice.
    ch._send(Reply(ReplyType.TEXT, TEXT), {"receiver": RECEIVER})

    # The parts that already went out are not re-sent, and the tail after the
    # failure is still attempted. No retry: each part is tried exactly once.
    assert ch.delivered == [PARTS[0], PARTS[2]]
    assert ch.attempts == PARTS


def test_the_tail_after_a_failed_part_is_still_delivered():
    """Control for the loop: a rejection must not end the answer early."""
    ch = _channel(fail_on={PARTS[0]})
    ch.send(Reply(ReplyType.TEXT, TEXT), {"receiver": RECEIVER})
    assert ch.delivered == [PARTS[1], PARTS[2]]


def test_a_total_failure_still_raises():
    """Nothing reached the user, so the caller may retry without duplicating."""
    ch = _channel(fail_on=set(PARTS))
    with pytest.raises(RuntimeError, match="all 3 text part"):
        ch.send(Reply(ReplyType.TEXT, TEXT), {"receiver": RECEIVER})
    assert ch.delivered == []


