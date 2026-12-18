"""A failed Feishu delivery must not consume the duplicate marker.

The marker is set before the message is built, so a failure while fetching
the access token used to leave the id marked: Feishu's redelivery was then
filtered as a repeat and the message was lost. The marker stays while the
message is being handled (a concurrent redelivery is still filtered), is
rolled back when handling fails before the context is queued, and is kept
once the context has reached produce().
"""
import json
import time
from unittest.mock import MagicMock

import pytest

from channel.feishu.feishu_channel import FeiShuChanel
from common.expired_dict import ExpiredDict


def _event(msg_id="om_retry"):
    return {
        "app_id": "cli_bot",
        "sender": {"sender_id": {"open_id": "ou_sender"}},
        "message": {
            "message_id": msg_id,
            "chat_id": "oc_chat",
            "chat_type": "p2p",
            "message_type": "text",
            "create_time": str(int(time.time() * 1000)),
            "content": json.dumps({"text": "hello"}),
        },
    }


def _channel(monkeypatch):
    channel = FeiShuChanel()
    monkeypatch.setattr(channel, "receivedMsgs", ExpiredDict(60))
    monkeypatch.setattr(channel, "_make_feishu_stream_callback", lambda *_: MagicMock())
    produced = []
    monkeypatch.setattr(channel, "produce", produced.append)
    return channel, produced


def test_failed_token_fetch_rolls_back_marker_so_retry_is_processed(monkeypatch):
    channel, produced = _channel(monkeypatch)
    attempts = []

    def flaky_token():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("network error fetching tenant token")
        return "tenant-token"

    monkeypatch.setattr(channel, "fetch_access_token", flaky_token)

    with pytest.raises(RuntimeError):
        channel._handle_message_event(_event())
    assert produced == []

    # Feishu redelivers the same message id; it must be processed now.
    channel._handle_message_event(_event())
    assert len(produced) == 1

    # And a further redelivery is a repeat again.
    channel._handle_message_event(_event())
    assert len(produced) == 1


def test_message_that_reached_produce_is_not_handled_again(monkeypatch):
    channel, produced = _channel(monkeypatch)
    monkeypatch.setattr(channel, "fetch_access_token", lambda: "tenant-token")

    def produce_then_fail(context):
        produced.append(context)
        raise RuntimeError("failed after queueing")

    monkeypatch.setattr(channel, "produce", produce_then_fail)

    with pytest.raises(RuntimeError):
        channel._handle_message_event(_event())
    assert len(produced) == 1

    # The context was queued, so the marker stays and a redelivery is
    # filtered instead of producing a second reply.
    channel._handle_message_event(_event())
    assert len(produced) == 1
