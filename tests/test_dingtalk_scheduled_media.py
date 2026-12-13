"""A scheduled send (no inbound msg) delivers images and files as media, not as their path."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.task.origin import delivery_context
from bridge.reply import Reply, ReplyType
from channel.dingtalk import dingtalk_channel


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
    instance.upload_media = lambda path, media_type="image": instance.uploads.append((path, media_type)) or "@media"
    instance.sent = []

    def post(url, headers=None, json=None, timeout=None):
        instance.sent.append((url, json))
        return _Response()

    monkeypatch.setattr(dingtalk_channel.requests, "post", post)
    monkeypatch.setattr(dingtalk_channel, "get_video_duration_ms", lambda path: 4000)
    return instance


def _context(is_group):
    return delivery_context({
        "channel_type": "dingtalk",
        "receiver": "cid" if is_group else "user",
        "is_group": is_group,
        "dingtalk_sender_staff_id": "staff",
    })


def _messages(channel):
    return [(body["msgKey"], json.loads(body["msgParam"])) for _, body in channel.sent]


@pytest.mark.parametrize("is_group", [True, False])
def test_scheduled_image_is_sent_after_its_text(channel, is_group):
    reply = Reply(ReplyType.IMAGE_URL, "file:///tmp/chart.png")
    reply.text_content = "Daily chart"

    channel.send(reply, _context(is_group))

    assert channel.uploads == [("file:///tmp/chart.png", "image")]
    assert _messages(channel) == [
        ("sampleText", {"content": "Daily chart"}),
        ("sampleImageMsg", {"photoURL": "@media"}),
    ]
    body = channel.sent[-1][1]
    assert body["robotCode"] == "robot"
    if is_group:
        assert body["openConversationId"] == "cid"
    else:
        assert body["userIds"] == ["staff"]


def test_scheduled_file_is_sent_as_a_file(channel):
    reply = Reply(ReplyType.FILE, "file:///tmp/a1b2.pdf")
    reply.file_name = "report.pdf"

    channel.send(reply, _context(False))

    assert channel.uploads == [("file:///tmp/a1b2.pdf", "file")]
    assert _messages(channel) == [
        ("sampleFile", {"mediaId": "@media", "fileName": "report.pdf", "fileType": "pdf"}),
    ]


def test_scheduled_video_is_sent_as_a_video(channel):
    channel.send(Reply(ReplyType.FILE, "file:///tmp/clip.mp4"), _context(True))

    assert channel.uploads == [("file:///tmp/clip.mp4", "video")]
    [(key, param)] = _messages(channel)
    assert key == "sampleVideo"
    assert (param["videoMediaId"], param["duration"]) == ("@media", "4")


def test_scheduled_single_chat_image_uses_the_contact_staff_id(channel, monkeypatch):
    from agent.guest import store

    contact = {"source": "dingtalk", "kind": "user", "user_id": "contact-staff"}
    monkeypatch.setattr(store, "contact_by_receiver", lambda instance, receiver: contact)
    context = _context(False)
    del context["dingtalk_sender_staff_id"]

    channel.send(Reply(ReplyType.IMAGE_URL, "file:///tmp/chart.png"), context)

    assert _messages(channel) == [("sampleImageMsg", {"photoURL": "@media"})]
    assert channel.sent[-1][1]["userIds"] == ["contact-staff"]
