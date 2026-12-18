import io
from unittest.mock import Mock

import pytest
import requests
from wechatpy.exceptions import WeChatClientException

from bridge.reply import Reply, ReplyType
from channel.wechat_kf import wechat_kf_channel


def _make_channel():
    channel = wechat_kf_channel.WechatKfChannel.__wrapped__.__new__(
        wechat_kf_channel.WechatKfChannel.__wrapped__
    )
    channel.client = Mock()
    channel._send_voice = Mock()
    channel._send_image = Mock()
    channel._send_video = Mock()
    channel._send_file = Mock()
    channel._send_text = Mock()
    return channel


def _make_context():
    ctx = Mock()
    ctx.kwargs = {}
    data = {
        "receiver": "user-1",
        "external_userid": "ext-user-1",
        "open_kfid": "kf-1",
    }
    ctx.__getitem__ = lambda _self, k: data[k]
    ctx.get = lambda k, default=None: data.get(k, default)
    return ctx


def test_send_image_upload_failure_raises():
    channel = _make_channel()
    channel.client.media.upload.side_effect = WeChatClientException(
        45009, "reach max api daily quota limit"
    )

    reply = Reply(ReplyType.IMAGE, io.BytesIO(b"\x89PNG\r\n\x1a\npayload"))
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel._send_image.assert_not_called()


def test_send_image_url_upload_failure_raises(tmp_path):
    channel = _make_channel()
    channel.client.media.upload.side_effect = WeChatClientException(
        40004, "invalid media type"
    )
    img = tmp_path / "pic.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\npayload")

    reply = Reply(ReplyType.IMAGE_URL, f"file://{img}")
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel._send_image.assert_not_called()


def test_send_image_url_download_failure_raises_without_leaking_url(monkeypatch):
    channel = _make_channel()
    secret_url = "https://example.com/private.png?token=super-secret-token"

    def fail_download(*_args, **_kwargs):
        raise requests.ConnectionError(f"failed to reach {secret_url}")

    monkeypatch.setattr(wechat_kf_channel, "download_bytes", fail_download)

    reply = Reply(ReplyType.IMAGE_URL, secret_url)
    with pytest.raises(RuntimeError) as exc_info:
        channel.send(reply, _make_context())

    assert "super-secret-token" not in str(exc_info.value)
    channel.client.media.upload.assert_not_called()
    channel._send_image.assert_not_called()


def test_send_voice_upload_failure_raises_and_cleans_up(monkeypatch, tmp_path):
    channel = _make_channel()
    channel.client.media.upload.side_effect = WeChatClientException(
        45009, "quota exceeded"
    )
    voice_file = tmp_path / "clip.wav"
    voice_file.write_bytes(b"fake-wav")

    def fake_any_to_amr(_src, dst):
        with open(dst, "wb") as f:
            f.write(b"fake-amr")

    monkeypatch.setattr(wechat_kf_channel, "any_to_amr", fake_any_to_amr)
    monkeypatch.setattr(wechat_kf_channel, "split_audio", lambda path, _ms: (1000, [path]))

    reply = Reply(ReplyType.VOICE, str(voice_file))
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    assert not voice_file.exists()
    channel._send_voice.assert_not_called()


def test_send_voice_import_error_raises_and_cleans_up(monkeypatch, tmp_path):
    channel = _make_channel()
    voice_file = tmp_path / "clip.wav"
    voice_file.write_bytes(b"fake-wav")

    def fail_convert(_src, _dst):
        raise ImportError("No module named 'pydub'")

    monkeypatch.setattr(wechat_kf_channel, "any_to_amr", fail_convert)

    reply = Reply(ReplyType.VOICE, str(voice_file))
    with pytest.raises(ImportError):
        channel.send(reply, _make_context())

    assert not voice_file.exists()
    channel._send_voice.assert_not_called()


def test_send_video_upload_failure_raises(tmp_path):
    channel = _make_channel()
    channel.client.media.upload.side_effect = WeChatClientException(
        45009, "quota exceeded"
    )
    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"fake-mp4")

    reply = Reply(ReplyType.VIDEO, f"file://{vid}")
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel._send_video.assert_not_called()


def test_send_video_url_download_failure_raises_without_leaking_url(monkeypatch):
    channel = _make_channel()
    secret_url = "https://example.com/private.mp4?token=video-secret-token"

    def fail_download(*_args, **_kwargs):
        raise requests.ConnectionError(f"failed to reach {secret_url}")

    monkeypatch.setattr(wechat_kf_channel, "download_bytes", fail_download)

    reply = Reply(ReplyType.VIDEO_URL, secret_url)
    with pytest.raises(RuntimeError) as exc_info:
        channel.send(reply, _make_context())

    assert "video-secret-token" not in str(exc_info.value)
    channel.client.media.upload.assert_not_called()
    channel._send_video.assert_not_called()


def test_send_file_missing_local_file_raises(tmp_path):
    channel = _make_channel()
    missing = tmp_path / "does-not-exist.pdf"

    reply = Reply(ReplyType.FILE, str(missing))
    with pytest.raises(OSError):
        channel.send(reply, _make_context())

    channel.client.media.upload.assert_not_called()
    channel._send_file.assert_not_called()


def test_send_file_upload_failure_raises(tmp_path):
    channel = _make_channel()
    channel.client.media.upload.side_effect = WeChatClientException(
        45009, "quota exceeded"
    )
    doc = tmp_path / "report.pdf"
    doc.write_bytes(b"%PDF-1.4")

    reply = Reply(ReplyType.FILE, str(doc))
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel._send_file.assert_not_called()


def test_send_file_remote_download_failure_raises_without_leaking_url(monkeypatch):
    channel = _make_channel()
    secret_url = "https://example.com/report.pdf?token=file-secret-token"

    def fail_download(*_args, **_kwargs):
        raise requests.ConnectionError(f"failed to reach {secret_url}")

    monkeypatch.setattr(wechat_kf_channel, "download_bytes", fail_download)

    reply = Reply(ReplyType.FILE, secret_url)
    with pytest.raises(RuntimeError) as exc_info:
        channel.send(reply, _make_context())

    assert "file-secret-token" not in str(exc_info.value)
    channel.client.media.upload.assert_not_called()
    channel._send_file.assert_not_called()


def test_send_file_with_text_content_does_not_duplicate_text_on_retry(monkeypatch, tmp_path):
    channel = _make_channel()
    channel.client.media.upload.side_effect = WeChatClientException(
        45009, "quota exceeded"
    )
    monkeypatch.setattr(wechat_kf_channel.time, "sleep", lambda _s: None)
    doc = tmp_path / "report.pdf"
    doc.write_bytes(b"%PDF-1.4")

    reply = Reply(ReplyType.FILE, str(doc))
    reply.text_content = "Here is the report summary."

    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel._send_text.assert_called_once_with("ext-user-1", "kf-1", "Here is the report summary.")
    assert reply.text_content is None
    channel._send_file.assert_not_called()
