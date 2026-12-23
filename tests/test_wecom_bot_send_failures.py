"""WeCom bot (websocket) media sends that fail must not look delivered to the caller."""

import pytest

from agent.tools.scheduler import integration
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.wecom_bot import wecom_bot_channel as mod


@pytest.fixture
def channel():
    cls = mod.WecomBotChannel.__wrapped__
    handle = cls.__new__(cls)
    handle.mode = "websocket"
    handle._stream_states = {}
    handle.sent = []
    handle._ws_send = handle.sent.append
    handle._upload_media = lambda *args, **kwargs: ""
    handle._ensure_image_format = lambda path: path
    return handle


def _scheduled_push():
    context = Context(ContextType.TEXT, "reminder")
    context["receiver"] = "user-1"
    context["isgroup"] = False
    return context


@pytest.mark.parametrize("reply_type,name", [
    (ReplyType.IMAGE, "a.png"),
    (ReplyType.FILE, "a.pdf"),
    (ReplyType.VIDEO, "a.mp4"),
    (ReplyType.VOICE, "a.amr"),
])
@pytest.mark.parametrize("exists", [True, False], ids=["upload-fails", "file-missing"])
def test_a_scheduled_media_push_that_fails_is_not_delivered(
    channel, tmp_path, monkeypatch, reply_type, name, exists
):
    path = tmp_path / name
    if exists:
        path.write_bytes(b"content")
    monkeypatch.setattr(integration.time, "sleep", lambda seconds: None)

    delivered = integration._deliver_result(
        channel, Reply(reply_type, str(path)), _scheduled_push(), {"id": "task-1"}
    )

    assert delivered is False
    assert channel.sent == []


@pytest.mark.parametrize("reply_type", [ReplyType.IMAGE_URL, ReplyType.FILE, ReplyType.VOICE])
def test_a_failed_download_raises_without_the_url(channel, monkeypatch, reply_type):
    def _fail(url, *args, **kwargs):
        raise ValueError(f"cannot fetch {url}")

    monkeypatch.setattr(mod, "_download_remote_media", _fail)

    with pytest.raises(RuntimeError) as error:
        channel.send(Reply(reply_type, "https://example.com/a.mp3?token=secret"), _scheduled_push())

    assert "secret" not in str(error.value)


def test_a_failed_image_reply_still_shows_the_user_a_notice(channel, tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(b"content")
    notices = []
    channel._send_text = lambda text, *args: notices.append(text)

    channel._send_image(str(path), "user-1", False, req_id="req-1")

    assert notices == ["[Image upload failed]"]


def test_a_retried_file_reply_sends_its_text_once(channel, tmp_path, monkeypatch):
    path = tmp_path / "a.pdf"
    path.write_bytes(b"content")
    reply = Reply(ReplyType.FILE, str(path))
    reply.text_content = "here is the report"
    monkeypatch.setattr(integration.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)

    assert integration._deliver_result(channel, reply, _scheduled_push(), {"id": "task-1"}) is False
    assert [frame["body"]["msgtype"] for frame in channel.sent] == ["markdown"]
