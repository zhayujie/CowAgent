"""A scheduled QQ send has no incoming message, so every reply went out as text.

An image, file or video therefore reached the user as a ``file://`` path (or a
URL). Those replies have to be uploaded and delivered as rich media, and a
failed upload must raise so the scheduler does not mark the task delivered.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


def _install(monkeypatch, *, file_status=200, msg_status=200):
    posts = []
    cls = qq_channel.QQChannel.__wrapped__
    channel = cls.__new__(cls)
    monkeypatch.setattr(channel, "_get_auth_headers", lambda: {})

    def post(url, json=None, **_):
        posts.append((url, json))
        if url.endswith("/files"):
            body = {"file_info": "fi-1"} if file_status in (200, 201) else {}
            return _Resp(file_status, body)
        return _Resp(msg_status, {})

    monkeypatch.setattr(qq_channel.requests, "post", post)
    monkeypatch.setattr(qq_channel.time, "sleep", lambda *_a, **_k: None)
    return channel, posts


def _context(receiver="u-openid-1", is_group=False):
    ctx = Context()
    ctx["msg"] = None
    ctx["receiver"] = receiver
    ctx["isgroup"] = is_group
    return ctx


def _urls(posts):
    return [url for url, _ in posts]


@pytest.mark.parametrize("is_group", [False, True])
def test_scheduled_image_is_uploaded_then_sent_as_rich_media(monkeypatch, is_group):
    channel, posts = _install(monkeypatch)
    receiver = "g-openid-1" if is_group else "u-openid-1"
    reply = Reply(ReplyType.IMAGE_URL, "https://cdn.example/chart.png")
    reply.text_content = "Daily chart"

    channel.send(reply, _context(receiver, is_group))

    kind = "groups" if is_group else "users"
    base = f"{qq_channel.QQ_API_BASE}/v2/{kind}/{receiver}"
    assert _urls(posts) == [f"{base}/messages", f"{base}/files", f"{base}/messages"]
    text, upload, media = (body for _, body in posts)
    assert text == {"content": "Daily chart", "msg_type": 0}
    assert upload["file_type"] == qq_channel.QQ_FILE_TYPE_IMAGE
    assert upload["url"] == "https://cdn.example/chart.png"
    assert upload["srv_send_msg"] is False
    assert "file_name" not in upload
    assert media == {"msg_type": 7, "media": {"file_info": "fi-1"}}
    assert "msg_id" not in text and "msg_id" not in media


def test_scheduled_local_image_is_uploaded_from_disk(monkeypatch, tmp_path):
    image = tmp_path / "chart.png"
    image.write_bytes(b"\x89PNG\r\n")
    channel, posts = _install(monkeypatch)

    channel.send(Reply(ReplyType.IMAGE, f"file://{image}"), _context("g-openid-1", True))

    base = f"{qq_channel.QQ_API_BASE}/v2/groups/g-openid-1"
    assert _urls(posts) == [f"{base}/files", f"{base}/messages"]
    upload, media = (body for _, body in posts)
    assert upload["file_type"] == qq_channel.QQ_FILE_TYPE_IMAGE
    assert upload["srv_send_msg"] is False
    assert upload.get("file_data")
    assert media["msg_type"] == 7
    assert "msg_id" not in media


def test_scheduled_file_keeps_its_name(monkeypatch, tmp_path):
    path = tmp_path / "a1b2c3"
    path.write_bytes(b"report")
    reply = Reply(ReplyType.FILE, str(path))
    reply.file_name = "report.pdf"
    channel, posts = _install(monkeypatch)

    channel.send(reply, _context())

    upload, media = (body for _, body in posts)
    assert upload["file_type"] == qq_channel.QQ_FILE_TYPE_FILE
    assert upload["file_name"] == "report.pdf"
    assert media == {"msg_type": 7, "media": {"file_info": "fi-1"}}
    assert "msg_id" not in media


@pytest.mark.parametrize("reply_type", [ReplyType.VIDEO, ReplyType.VIDEO_URL])
def test_scheduled_video_uses_the_video_file_type(monkeypatch, reply_type):
    channel, posts = _install(monkeypatch)

    channel.send(Reply(reply_type, "https://cdn.example/clip.mp4"), _context())

    upload, media = (body for _, body in posts)
    assert upload["file_type"] == qq_channel.QQ_FILE_TYPE_VIDEO
    assert upload["url"] == "https://cdn.example/clip.mp4"
    assert media["msg_type"] == 7
    assert "msg_id" not in media


def test_a_failed_scheduled_upload_raises_and_does_not_send_the_path(monkeypatch):
    channel, posts = _install(monkeypatch, file_status=400)

    with pytest.raises(RuntimeError):
        channel.send(Reply(ReplyType.IMAGE_URL, "https://cdn.example/chart.png"), _context())

    assert all(body.get("msg_type") != 0 for _, body in posts)
    assert all(body.get("content") != "https://cdn.example/chart.png" for _, body in posts)


def test_a_refused_scheduled_media_push_raises(monkeypatch):
    channel, posts = _install(monkeypatch, msg_status=500)

    with pytest.raises(RuntimeError):
        channel.send(Reply(ReplyType.IMAGE_URL, "https://cdn.example/chart.png"), _context())

    assert posts[-1][1]["msg_type"] == 7


def test_a_missing_scheduled_file_raises(monkeypatch, tmp_path):
    channel, posts = _install(monkeypatch)

    with pytest.raises(RuntimeError):
        channel.send(Reply(ReplyType.FILE, str(tmp_path / "gone.pdf")), _context())

    assert posts == []


def test_an_oversized_scheduled_file_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(qq_channel, "QQ_HARD_LIMIT_BYTES", 1)
    path = tmp_path / "huge.bin"
    path.write_bytes(b"xx")
    channel, posts = _install(monkeypatch)

    with pytest.raises(RuntimeError):
        channel.send(Reply(ReplyType.FILE, str(path)), _context())

    assert all(not url.endswith("/files") for url, _ in posts)


def test_scheduled_text_stays_a_plain_message(monkeypatch):
    channel, posts = _install(monkeypatch)

    channel.send(Reply(ReplyType.TEXT, "your scheduled report"), _context())

    assert posts == [
        (
            f"{qq_channel.QQ_API_BASE}/v2/users/u-openid-1/messages",
            {"content": "your scheduled report", "msg_type": 0},
        )
    ]
