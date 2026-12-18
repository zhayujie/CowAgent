"""A refused Weixin text bubble must reach the caller as a failure.

``send()`` raises when the context_token is missing because "a scheduled push
routes through this same send(), and the scheduler treats a silent return as
delivered and deletes a one-time task". The platform rejecting the bubble with
HTTP 200 + a non-zero ``ret``/``errcode`` (send window closed, quota used up) is
the same outcome, and a read timeout on the second chunk of a long answer is
worse: the tail was never attempted.
"""

import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from channel.weixin import weixin_channel as module  # noqa: E402


def _channel(send_results):
    """A Weixin channel whose send-API answers with *send_results* in order."""
    cls = module.WeixinChannel.__wrapped__
    channel = cls.__new__(cls)
    channel._context_tokens = {"user-1": "context-token"}
    channel._context_tokens_lock = threading.Lock()
    channel.api = MagicMock()
    channel.api.send_text.side_effect = list(send_results)
    return channel


def _long_text():
    """A body long enough to need three chunks, with no split-friendly breaks."""
    text = "x" * (module.TEXT_CHUNK_LIMIT * 2 + 100)
    chunks = module.WeixinChannel.__wrapped__._split_text(text, module.TEXT_CHUNK_LIMIT)
    assert len(chunks) == 3
    return text


def test_lost_ack_does_not_send_the_same_reply_with_a_new_id():
    channel = _channel([])
    channel.api = module.WeixinApi()
    ok = MagicMock()
    ok.json.return_value = {"ret": 0}
    with patch.object(requests, "post", side_effect=[requests.exceptions.ReadTimeout(), ok]) as post:
        channel._send_reply({"receiver": "user-1", "channel_type": "weixin"}, _reply("TEXT", "hello"))

    assert post.call_count == 1


def test_connect_failure_still_allows_the_chat_retry():
    channel = _channel([requests.exceptions.ConnectTimeout(), {"ret": 0}])
    with patch("channel.chat_channel.time"):
        channel._send(_reply("TEXT", "hello"), {"receiver": "user-1"})

    assert channel.api.send_text.call_count == 2


def test_scheduled_result_is_not_resent_after_a_lost_ack():
    from agent.tools.scheduler import integration

    channel = _channel([requests.exceptions.ReadTimeout("Read timed out."), {"ret": 0}])
    sink = {}
    with patch.object(integration, "time"):
        delivered = integration._deliver_result(
            channel, _reply("TEXT", "hello"), {"receiver": "user-1"}, {"id": "t1"}, sink)

    assert channel.api.send_text.call_count == 1
    assert not delivered
    assert "Read timed out" in sink["delivery_error"]


def test_a_closed_send_window_is_not_reported_as_delivered():
    channel = _channel([{"ret": 0, "errcode": 45009, "errmsg": "quota"}])

    with patch.object(module, "time", MagicMock()):
        with pytest.raises(RuntimeError, match="rejected"):
            channel._send_text("hello", "user-1", "context-token")

    assert channel._context_tokens["user-1"] == "context-token", (
        "a quota rejection says nothing about the cached context_token"
    )


def test_an_expired_session_raises_and_drops_the_token():
    channel = _channel([{"ret": -14, "errcode": -14}])

    with patch.object(module, "time", MagicMock()):
        with pytest.raises(RuntimeError, match="rejected"):
            channel._send_text("hello", "user-1", "context-token")

    assert "user-1" not in channel._context_tokens


def test_a_failed_middle_chunk_does_not_swallow_the_tail():
    text = _long_text()
    channel = _channel([
        {"ret": 0},
        requests.exceptions.ReadTimeout("Read timed out."),
        {"ret": 0},
    ])

    with patch.object(module, "time", MagicMock()):
        channel._send_text(text, "user-1", "context-token")

    assert channel.api.send_text.call_count == 3, (
        "the chunks after a rejected one must still be attempted"
    )


def test_a_partial_delivery_does_not_raise_into_a_full_resend():
    # ChatChannel._send retries a raising send() from the first chunk, which
    # would deliver the chunks that already went out a second and third time.
    channel = _channel([{"ret": 0}, {"ret": 0, "errcode": 45009}, {"ret": 0}])

    with patch.object(module, "time", MagicMock()):
        channel._send_text(_long_text(), "user-1", "context-token")

    assert channel.api.send_text.call_count == 3


def test_every_chunk_rejected_raises():
    channel = _channel([
        {"ret": 0, "errcode": 45009},
        requests.exceptions.ReadTimeout("Read timed out."),
        {"ret": -14, "errcode": -14},
    ])

    with patch.object(module, "time", MagicMock()):
        with pytest.raises(RuntimeError, match="3/3"):
            channel._send_text(_long_text(), "user-1", "context-token")


def test_a_fully_delivered_answer_stays_silent():
    channel = _channel([{"ret": 0}, {"ret": 0}, {"ret": 0}])

    with patch.object(module, "time", MagicMock()):
        channel._send_text(_long_text(), "user-1", "context-token")

    assert channel.api.send_text.call_count == 3


def test_a_response_without_ret_or_errcode_counts_as_delivered():
    channel = _channel([{"msgid": "m1"}])

    with patch.object(module, "time", MagicMock()):
        channel._send_text("hello", "user-1", "context-token")

    assert channel.api.send_text.call_count == 1


# ── media bubbles take the same verdict as text ────────────────────────
#
# `_check_send_response` reports a refusal in an HTTP 200 body. `_send_text`
# counts it; the three media senders called it and dropped the answer, logged
# "Image sent to ..." right after the platform said `errcode=45009`, and
# returned normally -- which the scheduler reads as delivered.

_MEDIA_UPLOAD = {
    "encrypt_query_param": "q", "aes_key_b64": "k", "ciphertext_size": 1, "raw_size": 1,
}


def _media_channel(send_result):
    """A Weixin channel whose media upload succeeds and whose send API refuses."""
    cls = module.WeixinChannel.__wrapped__
    channel = cls.__new__(cls)
    channel._context_tokens = {"user-1": "context-token"}
    channel._context_tokens_lock = threading.Lock()
    channel._persist_context_tokens_locked = lambda: None
    channel.api = MagicMock()
    for name in ("send_image_item", "send_file_item", "send_video_item"):
        getattr(channel.api, name).return_value = send_result
    channel._resolve_media = lambda path: (path, False)
    return channel


def _send_media(channel, sender, path):
    with patch.object(module, "upload_media_to_cdn", lambda *a, **k: dict(_MEDIA_UPLOAD)):
        return getattr(channel, sender)(path, "user-1", "context-token")


@pytest.mark.parametrize("sender,path,kind", [
    ("_send_image", "/tmp/shot.png", "image"),
    ("_send_file", "/tmp/report.pdf", "file"),
    ("_send_video", "/tmp/clip.mp4", "video"),
])
def test_a_refused_media_bubble_is_not_reported_as_delivered(sender, path, kind):
    channel = _media_channel({"ret": 0, "errcode": 45009, "errmsg": "quota"})

    with pytest.raises(RuntimeError, match=kind):
        _send_media(channel, sender, path)

    assert channel._context_tokens["user-1"] == "context-token", (
        "a quota rejection says nothing about the cached context_token"
    )


@pytest.mark.parametrize("sender,path,kind", [
    ("_send_image", "/tmp/shot.png", "image"),
    ("_send_file", "/tmp/report.pdf", "file"),
    ("_send_video", "/tmp/clip.mp4", "video"),
])
def test_an_expired_session_on_a_media_bubble_raises_and_drops_the_token(sender, path, kind):
    channel = _media_channel({"ret": -14, "errcode": -14})

    with pytest.raises(RuntimeError, match=kind):
        _send_media(channel, sender, path)

    assert "user-1" not in channel._context_tokens


@pytest.mark.parametrize("sender,path", [
    ("_send_image", "/tmp/shot.png"),
    ("_send_file", "/tmp/report.pdf"),
    ("_send_video", "/tmp/clip.mp4"),
])
def test_a_delivered_media_bubble_stays_silent(sender, path):
    channel = _media_channel({"ret": 0, "msgid": "m1"})

    _send_media(channel, sender, path)

    assert channel.api.send_image_item.call_count + channel.api.send_file_item.call_count \
        + channel.api.send_video_item.call_count == 1


# ── the caption bubble comes first, so a refused media must not re-raise ──
#
# `send()` posts a media reply's `text_content` as its own bubble before the
# media itself. Raising after that bubble landed makes the retry in
# `ChatChannel._send` (and the scheduler's `_deliver_result`) replay the whole
# `send()` from the caption, so the user reads it three times -- the partial
# delivery #4129/#4130 settled on "log only; raise only when nothing went out".


def _reply(type_name, content, text_content=""):
    from bridge.reply import Reply, ReplyType

    reply = Reply(getattr(ReplyType, type_name), content)
    reply.text_content = text_content
    return reply


def _send_reply(channel, reply):
    with patch.object(module, "time", MagicMock()), \
            patch.object(module, "upload_media_to_cdn", lambda *a, **k: dict(_MEDIA_UPLOAD)):
        channel.send(reply, {"receiver": "user-1"})


def test_a_refused_file_after_its_caption_went_out_does_not_raise():
    channel = _media_channel({"ret": 0, "errcode": 45009, "errmsg": "quota"})
    channel.api.send_text.return_value = {"ret": 0}

    _send_reply(channel, _reply("FILE", "/tmp/report.pdf", "here is the report"))

    assert channel.api.send_text.call_count == 1, "the caption is sent once, not three times"
    assert channel.api.send_file_item.call_count == 1


def test_a_lost_caption_ack_still_sends_the_file_once():
    channel = _media_channel({"ret": 0})
    channel.api.send_text.side_effect = requests.exceptions.ReadTimeout("Read timed out.")

    _send_reply(channel, _reply("FILE", "/tmp/report.pdf", "here is the report"))

    assert channel.api.send_text.call_count == 1
    assert channel.api.send_file_item.call_count == 1


def test_a_refused_file_with_no_caption_still_raises():
    """Nothing reached the user, so the scheduler must still see the failure."""
    channel = _media_channel({"ret": 0, "errcode": 45009, "errmsg": "quota"})

    with pytest.raises(RuntimeError, match="file"):
        _send_reply(channel, _reply("FILE", "/tmp/report.pdf"))

    assert channel.api.send_text.call_count == 0


def test_a_caption_that_never_went_out_leaves_the_refusal_fatal():
    """The caption itself was rejected, so nothing is delivered on a retry."""
    channel = _media_channel({"ret": 0, "errcode": 45009, "errmsg": "quota"})
    channel.api.send_text.return_value = {"ret": 0, "errcode": 45009, "errmsg": "quota"}

    with pytest.raises(RuntimeError, match="rejected"):
        _send_reply(channel, _reply("FILE", "/tmp/report.pdf", "here is the report"))

    assert channel.api.send_file_item.call_count == 0, "the refusal is already fatal"
