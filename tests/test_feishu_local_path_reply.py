"""File and video replies given as a plain local path must be uploaded.

The keyword plugin and the LinkAI bot download the file first and put its
path, without a ``file://`` prefix, into the reply. Feishu treated anything
that did not start with ``file://`` as a URL to download, so the upload
failed and the user never got the file.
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
    return ctx


def _fake_post(uploads, messages):
    def post(url, files=None, data=None, headers=None, json=None, timeout=None, **kwargs):
        response = MagicMock()
        if url.endswith("/im/v1/files"):
            uploads.append(data)
            response.json.return_value = {"code": 0, "data": {"file_key": "file_v2_key"}}
        else:
            messages.append(json)
            response.json.return_value = {"code": 0, "data": {"message_id": "om_1"}}
        return response

    return post


@pytest.mark.parametrize(
    "reply_type, name, msg_type",
    [
        (ReplyType.FILE, "report.pdf", "file"),
        (ReplyType.VIDEO, "demo.mp4", "media"),
    ],
)
def test_plain_local_path_is_uploaded(tmp_path, reply_type, name, msg_type):
    local = tmp_path / name
    local.write_bytes(b"data")
    channel = _channel()
    uploads, messages = [], []
    with (
        patch.object(channel, "fetch_access_token", return_value="t-valid"),
        patch.object(channel, "_get_video_duration", return_value=1000),
        patch("channel.feishu.feishu_channel.requests.post", side_effect=_fake_post(uploads, messages)),
    ):
        channel.send(Reply(reply_type, str(local)), _context())

    assert [u["file_name"] for u in uploads] == [name]
    assert [m["msg_type"] for m in messages] == [msg_type]
    assert json.loads(messages[0]["content"])["file_key"] == "file_v2_key"


def test_file_url_prefix_still_works(tmp_path):
    local = tmp_path / "report.pdf"
    local.write_bytes(b"data")
    uploads, messages = [], []
    with patch("channel.feishu.feishu_channel.requests.post", side_effect=_fake_post(uploads, messages)):
        assert _channel()._upload_file_url(f"file://{local}", "t-valid") == "file_v2_key"
    assert uploads[0]["file_name"] == "report.pdf"
