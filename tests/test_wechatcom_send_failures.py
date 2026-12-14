"""Regression tests ensuring WechatComAppChannel.send() propagates upload/download failures."""

import io
from unittest.mock import MagicMock, patch

import pytest
from wechatpy.exceptions import WeChatClientException

from bridge.context import Context
from bridge.reply import Reply, ReplyType
from channel.wechatcom import wechatcomapp_channel as mod


def _channel():
    cls = mod.WechatComAppChannel.__wrapped__
    channel = cls.__new__(cls)
    channel.agent_id = "1000002"
    channel.client = MagicMock()
    return channel


def _context():
    ctx = Context()
    ctx["receiver"] = "user-1"
    return ctx


def test_send_raises_when_image_upload_fails():
    channel = _channel()
    channel.client.media.upload.side_effect = WeChatClientException(40004, "invalid media type")

    with pytest.raises(WeChatClientException):
        channel.send(Reply(ReplyType.IMAGE, io.BytesIO(b"png-bytes")), _context())

    channel.client.message.send_image.assert_not_called()


def test_send_raises_when_image_url_upload_fails(tmp_path):
    img = tmp_path / "pic.png"
    img.write_bytes(b"png-bytes")
    channel = _channel()
    channel.client.media.upload.side_effect = WeChatClientException(40004, "invalid media type")

    with pytest.raises(WeChatClientException):
        channel.send(Reply(ReplyType.IMAGE_URL, f"file://{img}"), _context())

    channel.client.message.send_image.assert_not_called()


def test_send_raises_when_image_url_download_fails():
    channel = _channel()

    with patch.object(mod, "download_bytes", side_effect=OSError("connection reset")):
        with pytest.raises(RuntimeError, match="image download failed: OSError"):
            channel.send(Reply(ReplyType.IMAGE_URL, "https://example.com/signed.png?sig=secret"), _context())

    channel.client.media.upload.assert_not_called()
    channel.client.message.send_image.assert_not_called()


def test_send_raises_when_voice_upload_fails(tmp_path):
    source = tmp_path / "reply.wav"
    source.write_bytes(b"audio")
    amr = tmp_path / "reply.amr"
    channel = _channel()
    channel.client.media.upload.side_effect = WeChatClientException(40004, "upload refused")

    def _convert(src, dst):
        open(dst, "wb").close()

    with (
        patch.object(mod, "any_to_amr", _convert),
        patch.object(mod, "split_audio", return_value=(1000, [str(amr)])),
    ):
        with pytest.raises(WeChatClientException):
            channel.send(Reply(ReplyType.VOICE, str(source)), _context())

    channel.client.message.send_voice.assert_not_called()
    assert not source.exists()
    assert not amr.exists()


def test_send_raises_when_file_upload_fails(tmp_path):
    doc = tmp_path / "report.pdf"
    doc.write_bytes(b"pdf-bytes")
    channel = _channel()
    channel.client.media.upload.side_effect = WeChatClientException(40004, "upload refused")

    with pytest.raises(WeChatClientException):
        channel.send(Reply(ReplyType.FILE, f"file://{doc}"), _context())

    channel.client.message.send_file.assert_not_called()


def test_send_raises_when_video_upload_fails(tmp_path):
    clip = tmp_path / "demo.mp4"
    clip.write_bytes(b"mp4-bytes")
    channel = _channel()
    channel.client.media.upload.side_effect = WeChatClientException(40004, "upload refused")

    with pytest.raises(WeChatClientException):
        channel.send(Reply(ReplyType.VIDEO, f"file://{clip}"), _context())

    channel.client.message.send_video.assert_not_called()


def test_file_retry_does_not_duplicate_text_content(tmp_path):
    doc = tmp_path / "report.pdf"
    doc.write_bytes(b"pdf-bytes")
    channel = _channel()
    channel.client.media.upload.side_effect = [
        WeChatClientException(40004, "transient upload failure"),
        {"media_id": "media-ok"},
    ]

    reply = Reply(ReplyType.FILE, f"file://{doc}")
    reply.text_content = "Here is the report"
    ctx = _context()

    with pytest.raises(WeChatClientException):
        channel.send(reply, ctx)

    # Retry with the same reply object should not re-send text_content.
    channel.send(reply, ctx)

    assert channel.client.message.send_text.call_count == 1
    assert channel.client.message.send_file.call_count == 1
