"""A file reply's text must reach Feishu once, even when the upload is retried.

FeiShuChanel.send() posts ``reply.text_content`` before it uploads the file.
When the upload fails, send() raises and ChatChannel._send() calls send()
again with the same reply, so the text must be cleared once it went out.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.feishu.feishu_channel import FeiShuChanel


def _channel():
    cls = FeiShuChanel.__wrapped__
    channel = cls.__new__(cls)
    channel.feishu_app_id = "cli_test_app_id"
    channel.feishu_app_secret = "test_app_secret"
    channel.feishu_domain = "https://open.feishu.cn"
    return channel


def _context():
    ctx = Context(ContextType.TEXT, "send me the report", kwargs={})
    ctx["isgroup"] = False
    ctx["receiver"] = "ou_test_user"
    ctx["feishu_plain_fallback"] = True
    return ctx


def _posted_texts(mock_post):
    texts = []
    for call in mock_post.call_args_list:
        body = call.kwargs["json"]
        if body["msg_type"] == "text":
            texts.append(json.loads(body["content"])["text"])
    return texts


@pytest.mark.parametrize(
    "reply_type, content, upload",
    [
        (ReplyType.FILE, "/tmp/report.pdf", "_upload_file_url"),
        (ReplyType.VIDEO, "/tmp/demo.mp4", "_upload_video_url"),
    ],
)
def test_text_sent_once_when_upload_is_retried(reply_type, content, upload):
    channel = _channel()
    reply = Reply(reply_type, content)
    reply.text_content = "Here is the file you asked for."
    ok = MagicMock()
    ok.json.return_value = {"code": 0}
    with (
        patch.object(channel, "fetch_access_token", return_value="t-valid"),
        patch.object(channel, upload, return_value=None) as mock_upload,
        patch("channel.feishu.feishu_channel.requests.post", return_value=ok) as mock_post,
        patch("channel.chat_channel.time.sleep"),
        patch("time.sleep"),
    ):
        channel._send(reply, _context())

    # The first attempt and both retries try the upload ...
    assert mock_upload.call_count == 3
    # ... but the text only goes out on the first one.
    assert _posted_texts(mock_post) == ["Here is the file you asked for."]
