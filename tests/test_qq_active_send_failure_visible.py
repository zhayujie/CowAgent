"""A rejected QQ active push must not look delivered to the scheduler.

``_post_message`` documents that it "Returns True on success so callers can
fall back ... when the platform rejects it". Every reply path consumes that
verdict, except ``_active_send_text`` -- the no-original-message path used by
scheduled pushes -- which drops it and returns normally.

``_deliver_result`` decides delivery by catching an exception from
``channel.send()``. A silent ``return`` therefore counts as delivered: the
result is remembered, the run is logged "executed successfully, result sent",
and a one-shot task is finished/deleted. QQ actively refuses these pushes
(monthly active-message quota, invalid/expired receiver openid), so the user
gets no notification and the task is gone.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge.context import Context  # noqa: E402
from bridge.reply import Reply, ReplyType  # noqa: E402
from channel.qq.qq_channel import QQChannel  # noqa: E402


def _channel(post_result):
    """A QQChannel whose transport answers ``post_result``."""
    cls = QQChannel.__wrapped__  # undo @singleton
    ch = cls.__new__(cls)
    calls = []

    def post(url, body, event_type):
        calls.append((url, body, event_type))
        return post_result

    ch._post_message = post
    return ch, calls


def _scheduled_context(receiver="u-openid-1", is_group=False):
    ctx = Context()
    ctx["msg"] = None
    ctx["receiver"] = receiver
    ctx["isgroup"] = is_group
    return ctx


def test_a_rejected_active_push_raises_so_the_task_is_not_marked_delivered():
    channel, _ = _channel(post_result=False)

    with pytest.raises(Exception):
        channel.send(Reply(ReplyType.TEXT, "your scheduled report"), _scheduled_context())


def test_a_delivered_active_push_stays_silent():
    channel, calls = _channel(post_result=True)

    channel.send(Reply(ReplyType.TEXT, "your scheduled report"), _scheduled_context())

    assert len(calls) == 1


def test_group_active_push_reports_rejection_too():
    channel, _ = _channel(post_result=False)

    with pytest.raises(Exception):
        channel.send(Reply(ReplyType.TEXT, "group digest"),
                     _scheduled_context(receiver="g-openid-1", is_group=True))


@pytest.mark.parametrize("receiver", ["", None])
def test_active_text_send_with_empty_receiver_raises(receiver):
    channel, calls = _channel(post_result=True)

    with pytest.raises(RuntimeError, match="No receiver"):
        channel.send(Reply(ReplyType.TEXT, "scheduled report"),
                     _scheduled_context(receiver=receiver))

    assert calls == []


@pytest.mark.parametrize("receiver", ["", None])
def test_active_media_send_with_empty_receiver_raises(receiver):
    channel, calls = _channel(post_result=True)

    with pytest.raises(RuntimeError, match="No receiver"):
        channel.send(Reply(ReplyType.IMAGE_URL, "https://example.com/report.png"),
                     _scheduled_context(receiver=receiver))

    assert calls == []
