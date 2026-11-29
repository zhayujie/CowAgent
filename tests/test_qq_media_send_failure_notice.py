"""A failed video send has to reach the user, not just the log.

``QQChannel`` answers a failed image or file send in the conversation
(``[Image send failed]`` / ``[File upload failed]`` ...), but ``_send_media`` —
the video path — only wrote to the log. A user who asked for a video therefore
got no reply at all when the file was missing or the upload was rejected.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from channel.qq.qq_channel import (  # noqa: E402
    QQ_FILE_TYPE_VIDEO,
    QQ_FILE_TYPE_VOICE,
    QQChannel,
)

EVENT = "GROUP_AT_MESSAGE_CREATE"


def _qq_channel_class():
    """The undecorated class behind the ``@singleton`` channel."""
    return QQChannel.__wrapped__


class _Channel:
    """A QQChannel with the two send sinks captured instead of delivered."""

    def __init__(self):
        self.texts = []
        self.media = []
        self.uploads = []

    def install(self, upload_result=""):
        cls = _qq_channel_class()
        ch = cls.__new__(cls)
        ch._send_text = lambda content, msg, event_type, msg_id: self.texts.append(content)
        ch._send_media_msg = lambda info, msg, event_type, msg_id: self.media.append(info)
        ch._reject_oversized_local_file = lambda *args, **kwargs: False

        def upload(*args, **kwargs):
            self.uploads.append(args)
            return upload_result

        ch._upload_local_file = upload
        ch._upload_rich_media = upload
        return ch


@pytest.mark.parametrize(
    "file_type, label",
    [(QQ_FILE_TYPE_VIDEO, "Video"), (QQ_FILE_TYPE_VOICE, "Voice")],
)
def test_a_missing_media_file_is_reported_in_the_conversation(tmp_path, file_type, label):
    sink = _Channel()
    channel = sink.install()

    channel._send_media(str(tmp_path / "gone.mp4"), None, EVENT, "msg-1", file_type)

    assert sink.texts == [f"[{label} send failed]"]
    assert sink.media == []
    assert sink.uploads == []


def test_a_failed_local_video_upload_is_reported_in_the_conversation(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    sink = _Channel()
    channel = sink.install(upload_result="")

    channel._send_media(str(video), None, EVENT, "msg-1", QQ_FILE_TYPE_VIDEO)

    assert sink.texts == ["[Video upload failed]"]
    assert sink.media == []


def test_a_failed_remote_video_upload_is_reported_in_the_conversation():
    sink = _Channel()
    channel = sink.install(upload_result=None)

    channel._send_media(
        "https://example.com/clip.mp4", None, EVENT, "msg-1", QQ_FILE_TYPE_VIDEO
    )

    assert sink.texts == ["[Video upload failed]"]
    assert sink.media == []


def test_a_delivered_video_sends_no_failure_notice(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    sink = _Channel()
    channel = sink.install(upload_result="file-info-token")

    channel._send_media(str(video), None, EVENT, "msg-1", QQ_FILE_TYPE_VIDEO)

    assert sink.media == ["file-info-token"]
    assert sink.texts == []


def test_an_unsupported_event_still_falls_back_to_text(tmp_path):
    sink = _Channel()
    channel = sink.install()

    channel._send_media("https://example.com/clip.mp4", None, "OTHER_EVENT", "msg-1",
                        QQ_FILE_TYPE_VIDEO)

    assert sink.texts == ["https://example.com/clip.mp4"]
    assert sink.media == []
