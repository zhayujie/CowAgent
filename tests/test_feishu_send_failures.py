"""Regression tests ensuring FeiShuChanel.send() raises on token and upload failures."""

from unittest.mock import patch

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
    ctx = Context(ContextType.TEXT, "scheduled push", kwargs={})
    ctx["isgroup"] = False
    ctx["receiver"] = "ou_test_user"
    return ctx


def test_send_raises_when_access_token_unavailable():
    channel = _channel()
    with (
        patch.object(channel, "fetch_access_token", return_value=""),
        patch("channel.feishu.feishu_channel.requests.post") as mock_post,
    ):
        with pytest.raises(RuntimeError, match="access token"):
            channel.send(Reply(ReplyType.TEXT, "hello"), _context())
    mock_post.assert_not_called()


def test_send_raises_when_image_upload_fails():
    channel = _channel()
    with (
        patch.object(channel, "fetch_access_token", return_value="t-valid"),
        patch.object(channel, "_upload_image_url", return_value=None),
        patch("channel.feishu.feishu_channel.requests.post") as mock_post,
    ):
        with pytest.raises(RuntimeError, match="upload image failed"):
            channel.send(Reply(ReplyType.IMAGE_URL, "https://example.com/a.png"), _context())
    mock_post.assert_not_called()


def test_send_raises_when_video_upload_fails():
    channel = _channel()
    with (
        patch.object(channel, "fetch_access_token", return_value="t-valid"),
        patch.object(channel, "_upload_video_url", return_value=None),
        patch("channel.feishu.feishu_channel.requests.post") as mock_post,
    ):
        with pytest.raises(RuntimeError, match="upload video failed"):
            channel.send(Reply(ReplyType.VIDEO, "/tmp/demo.mp4"), _context())
    mock_post.assert_not_called()


def test_send_raises_when_file_upload_fails():
    channel = _channel()
    with (
        patch.object(channel, "fetch_access_token", return_value="t-valid"),
        patch.object(channel, "_upload_file_url", return_value=None),
        patch("channel.feishu.feishu_channel.requests.post") as mock_post,
    ):
        with pytest.raises(RuntimeError, match="upload file failed"):
            channel.send(Reply(ReplyType.FILE, "/tmp/report.pdf"), _context())
    mock_post.assert_not_called()


def test_send_raises_when_audio_upload_fails():
    channel = _channel()
    with (
        patch.object(channel, "fetch_access_token", return_value="t-valid"),
        patch.object(channel, "_upload_audio", return_value=None),
        patch("channel.feishu.feishu_channel.requests.post") as mock_post,
    ):
        with pytest.raises(RuntimeError, match="upload audio failed"):
            channel.send(Reply(ReplyType.VOICE, "/tmp/voice.opus"), _context())
    mock_post.assert_not_called()
