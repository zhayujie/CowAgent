"""A text reply the customer-service API refused must not read as delivered.

``_post_send_msg`` reports a rejection as ``errcode`` in the response body, so
the split loop has to look at the value: returning normally tells the caller
(and the scheduler, which reads a silent return as delivered) that the answer
reached the user.
"""

import pytest

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.wechat_kf import wechat_kf_channel

PARTS = ["AAAAA-0001", "BBBBB-0002", "CCCCC-0003"]
TEXT = "".join(PARTS)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    monkeypatch.setattr(wechat_kf_channel, "MAX_UTF8_LEN", 10)


def _context():
    return Context(ContextType.TEXT, TEXT, {"receiver": "user-1",
                                            "external_userid": "wm-1",
                                            "open_kfid": "kf-1"})


def _channel(reject=()):
    """A channel whose kf/send_msg calls are recorded instead of delivered."""
    cls = wechat_kf_channel.WechatKfChannel.__wrapped__
    ch = cls.__new__(cls)
    ch.attempts = []
    ch.delivered = []
    ch.rejected = set(reject)

    def send_text(external_userid, open_kfid, content):
        ch.attempts.append(content)
        if content in ch.rejected:
            return {"errcode": 93000, "errmsg": "no available service"}
        ch.delivered.append(content)
        return {"errcode": 0, "errmsg": "ok"}

    ch._send_text = send_text
    return ch


def test_split_text_really_becomes_three_parts():
    """Control: the fixture text splits the way the tests below assume."""
    ch = _channel()
    ch.send(Reply(ReplyType.TEXT, TEXT), _context())
    assert ch.delivered == PARTS


def test_every_part_refused_raises_instead_of_returning():
    ch = _channel(reject=set(PARTS))
    with pytest.raises(RuntimeError, match="all 3 text part"):
        ch.send(Reply(ReplyType.TEXT, TEXT), _context())
    assert ch.delivered == []


def test_a_refused_middle_part_still_delivers_the_tail():
    """Control for the loop: one rejection must not end the answer early."""
    ch = _channel(reject={PARTS[1]})
    ch.send(Reply(ReplyType.TEXT, TEXT), _context())
    assert ch.delivered == [PARTS[0], PARTS[2]]
    assert ch.attempts == PARTS


def test_a_single_refused_part_raises_too():
    ch = _channel(reject={"short"})
    with pytest.raises(RuntimeError, match="all 1 text part"):
        ch.send(Reply(ReplyType.TEXT, "short"), _context())
