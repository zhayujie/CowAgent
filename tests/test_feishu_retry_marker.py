import json
import time
from unittest.mock import MagicMock

import pytest

from channel.feishu.feishu_channel import FeiShuChanel
from common.expired_dict import ExpiredDict


def _event(msg_id, create_time):
    return {
        "app_id": "cli_bot",
        "sender": {"sender_id": {"open_id": "ou_user"}},
        "message": {
            "message_id": msg_id,
            "chat_id": "oc_chat",
            "chat_type": "p2p",
            "message_type": "text",
            "create_time": create_time,
            "content": json.dumps({"text": "hello"}),
        },
    }


def test_failed_feishu_event_does_not_block_its_retry(monkeypatch):
    channel = FeiShuChanel()
    channel.receivedMsgs = ExpiredDict(60)
    channel._message_sessions = ExpiredDict(60)
    monkeypatch.setattr(channel, "fetch_access_token", lambda: "tenant-token")
    monkeypatch.setattr(channel, "_make_feishu_stream_callback", lambda *_: MagicMock())
    produced = []
    monkeypatch.setattr(channel, "produce", produced.append)

    with pytest.raises(ValueError):
        channel._handle_message_event(_event("om_retry", "not-a-number"))

    assert "om_retry" not in channel.receivedMsgs

    channel._handle_message_event(
        _event("om_retry", str(int(time.time() * 1000)))
    )

    assert len(produced) == 1
    assert produced[0]["request_id"] == "om_retry"
    assert "om_retry" in channel.receivedMsgs
