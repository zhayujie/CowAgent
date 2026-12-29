"""A scheduled QQ media reply sent its text again on every retry.

``_active_send_media`` posts ``reply.text_content`` before it uploads the
file. When the upload fails it raises, and the scheduler's ``_deliver_result``
calls ``send()`` again with the same reply, so the text went out once per
attempt while the file never arrived.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.tools.scheduler import integration  # noqa: E402
from bridge.context import Context  # noqa: E402
from bridge.reply import Reply, ReplyType  # noqa: E402
from channel.qq import qq_channel  # noqa: E402


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = {} if body is None else body
        self.text = str(self._body)

    def json(self):
        return self._body


def _install(monkeypatch):
    posts = []
    cls = qq_channel.QQChannel.__wrapped__
    channel = cls.__new__(cls)
    monkeypatch.setattr(channel, "_get_auth_headers", lambda: {})

    def post(url, json=None, **_):
        posts.append((url, json))
        if url.endswith("/files"):
            return _Resp(500, {})
        return _Resp(200, {})

    monkeypatch.setattr(qq_channel.requests, "post", post)
    monkeypatch.setattr(qq_channel.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(integration.time, "sleep", lambda *_a, **_k: None)
    return channel, posts


@pytest.mark.parametrize(
    "reply_type, url",
    [
        (ReplyType.IMAGE_URL, "https://cdn.example/chart.png"),
        (ReplyType.FILE, "https://cdn.example/report.pdf"),
        (ReplyType.VIDEO_URL, "https://cdn.example/clip.mp4"),
    ],
)
def test_scheduled_media_text_is_sent_once_when_upload_is_retried(monkeypatch, reply_type, url):
    channel, posts = _install(monkeypatch)
    reply = Reply(reply_type, url)
    reply.text_content = "Here is today's report"
    ctx = Context()
    ctx["msg"] = None
    ctx["receiver"] = "u-openid-1"
    ctx["isgroup"] = False
    sink = {}

    delivered = integration._deliver_result(channel, reply, ctx, {"id": "t1"}, sink)

    assert delivered is False
    assert "upload failed" in sink["delivery_error"]
    texts = [body for url_, body in posts if url_.endswith("/messages")]
    uploads = [body for url_, body in posts if url_.endswith("/files")]
    assert texts == [{"content": "Here is today's report", "msg_type": 0}]
    assert len(uploads) == len(integration._DELIVERY_RETRY_DELAYS) + 1
