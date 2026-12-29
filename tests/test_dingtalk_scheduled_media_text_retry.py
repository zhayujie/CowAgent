"""A scheduled DingTalk media reply sent its text again on every retry.

``_send_scheduled_media`` posts ``reply.text_content`` before it uploads the
file. When the upload fails, ``send()`` raises and the scheduler's
``_deliver_result`` calls ``send()`` again with the same reply, so the text
went out once per attempt while the file never arrived.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.task.origin import delivery_context  # noqa: E402
from agent.tools.scheduler import integration  # noqa: E402
from bridge.reply import Reply, ReplyType  # noqa: E402
from channel.dingtalk import dingtalk_channel  # noqa: E402


class _Response:
    status_code = 200
    text = "{}"

    def json(self):
        return {"processQueryKey": "k"}


@pytest.fixture
def channel(monkeypatch):
    cls = dingtalk_channel.DingTalkChanel.__wrapped__
    instance = cls.__new__(cls)
    instance._robot_code = "robot"
    instance._creds = {}
    instance.get_access_token = lambda: "token"
    instance.uploads = []
    # The upload fails on every attempt.
    instance.upload_media = lambda path, media_type="image": instance.uploads.append((path, media_type)) or None
    instance.sent = []

    def post(url, headers=None, json=None, timeout=None):
        instance.sent.append((url, json))
        return _Response()

    monkeypatch.setattr(dingtalk_channel.requests, "post", post)
    monkeypatch.setattr(integration.time, "sleep", lambda *_a, **_k: None)
    return instance


@pytest.mark.parametrize("is_group", [True, False])
@pytest.mark.parametrize(
    "reply_type, path",
    [
        (ReplyType.IMAGE_URL, "file:///tmp/chart.png"),
        (ReplyType.FILE, "file:///tmp/report.pdf"),
    ],
)
def test_scheduled_media_text_is_sent_once_when_upload_is_retried(channel, reply_type, path, is_group):
    reply = Reply(reply_type, path)
    reply.text_content = "Here is today's report"
    context = delivery_context({
        "channel_type": "dingtalk",
        "receiver": "cid" if is_group else "user",
        "is_group": is_group,
        "dingtalk_sender_staff_id": "staff",
    })
    sink = {}

    delivered = integration._deliver_result(channel, reply, context, {"id": "t1"}, sink)

    assert delivered is False
    assert "could not be sent" in sink["delivery_error"]
    messages = [(body["msgKey"], json.loads(body["msgParam"])) for _, body in channel.sent]
    assert messages == [("sampleText", {"content": "Here is today's report"})]
    assert len(channel.uploads) == len(integration._DELIVERY_RETRY_DELAYS) + 1
