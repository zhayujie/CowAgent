import io
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from wechatpy.exceptions import WeChatClientException

from bridge.reply import Reply, ReplyType
from channel.wechatmp import wechatmp_channel


def _make_channel(passive=False):
    channel = wechatmp_channel.WechatMPChannel.__wrapped__.__new__(
        wechatmp_channel.WechatMPChannel.__wrapped__
    )
    channel.passive_reply = passive
    channel.cache_dict = defaultdict(list)
    channel.client = Mock()
    return channel


def _make_context():
    return {"receiver": "user-1", "msg": SimpleNamespace(msg_id="msg-1")}


def test_send_image_upload_failure_raises():
    channel = _make_channel(passive=False)
    channel.client.media.upload.side_effect = WeChatClientException(45009, "reach max api daily quota limit")

    reply = Reply(ReplyType.IMAGE, io.BytesIO(b"\x89PNG\r\n\x1a\npayload"))
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel.client.message.send_image.assert_not_called()


def test_send_image_url_upload_failure_raises(tmp_path):
    channel = _make_channel(passive=False)
    channel.client.media.upload.side_effect = WeChatClientException(40004, "invalid media type")
    img = tmp_path / "pic.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\npayload")

    reply = Reply(ReplyType.IMAGE_URL, f"file://{img}")
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel.client.message.send_image.assert_not_called()


def test_send_image_url_download_failure_raises_without_leaking_url(monkeypatch):
    channel = _make_channel(passive=False)
    secret_url = "https://example.com/private.png?token=super-secret-token"

    def fail_download(*_args, **_kwargs):
        raise requests.ConnectionError(f"failed to reach {secret_url}")

    monkeypatch.setattr(wechatmp_channel, "download_bytes", fail_download)

    reply = Reply(ReplyType.IMAGE_URL, secret_url)
    with pytest.raises(RuntimeError) as exc_info:
        channel.send(reply, _make_context())

    assert "super-secret-token" not in str(exc_info.value)
    channel.client.media.upload.assert_not_called()
    channel.client.message.send_image.assert_not_called()


def test_send_voice_upload_failure_raises_and_cleans_up(monkeypatch, tmp_path):
    channel = _make_channel(passive=False)
    channel.client.media.upload.side_effect = WeChatClientException(45009, "quota exceeded")
    voice_file = tmp_path / "clip.mp3"
    voice_file.write_bytes(b"fake-mp3")

    monkeypatch.setattr(wechatmp_channel, "split_audio", lambda path, _ms: (1000, [path]))

    reply = Reply(ReplyType.VOICE, str(voice_file))
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    assert not voice_file.exists()
    channel.client.message.send_voice.assert_not_called()


def test_send_voice_import_error_raises_and_cleans_up(monkeypatch, tmp_path):
    channel = _make_channel(passive=False)
    voice_file = tmp_path / "clip.wav"
    voice_file.write_bytes(b"fake-wav")

    def fail_convert(_src, _dst):
        raise ImportError("No module named 'pydub'")

    monkeypatch.setattr(wechatmp_channel, "any_to_mp3", fail_convert)

    reply = Reply(ReplyType.VOICE, str(voice_file))
    with pytest.raises(ImportError):
        channel.send(reply, _make_context())

    assert not voice_file.exists()
    channel.client.message.send_voice.assert_not_called()


def test_send_video_upload_failure_raises():
    channel = _make_channel(passive=False)
    channel.client.media.upload.side_effect = WeChatClientException(45009, "quota exceeded")

    reply = Reply(ReplyType.VIDEO, io.BytesIO(b"fake-mp4"))
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel.client.message.send_video.assert_not_called()


def test_send_video_url_upload_failure_raises(monkeypatch):
    channel = _make_channel(passive=False)
    channel.client.media.upload.side_effect = WeChatClientException(45009, "quota exceeded")
    monkeypatch.setattr(wechatmp_channel, "download_bytes", lambda *_a, **_kw: b"fake-mp4")

    reply = Reply(ReplyType.VIDEO_URL, "https://example.com/clip.mp4")
    with pytest.raises(WeChatClientException):
        channel.send(reply, _make_context())

    channel.client.message.send_video.assert_not_called()


def test_send_video_url_download_failure_raises_without_leaking_url(monkeypatch):
    channel = _make_channel(passive=False)
    secret_url = "https://example.com/private.mp4?token=super-secret-token"

    def fail_download(*_args, **_kwargs):
        raise requests.Timeout(f"timeout for {secret_url}")

    monkeypatch.setattr(wechatmp_channel, "download_bytes", fail_download)

    reply = Reply(ReplyType.VIDEO_URL, secret_url)
    with pytest.raises(RuntimeError) as exc_info:
        channel.send(reply, _make_context())

    assert "super-secret-token" not in str(exc_info.value)
    channel.client.media.upload.assert_not_called()
    channel.client.message.send_video.assert_not_called()
