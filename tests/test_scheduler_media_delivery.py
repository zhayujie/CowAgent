"""Scheduled media replies must deliver their image text and extra attachments.

``_deliver_result`` calls ``channel.send`` directly instead of
``ChatChannel._send_reply``. Channels such as Slack, Feishu, Telegram, Discord,
Weixin, WeCom, and WeChat rely on ``_send_reply`` to post an image reply's
``text_content`` as a preceding ``TEXT`` message and to forward
``extra_replies``. Without that expansion, a scheduled ``skill_call`` or inline
``agent_task`` drops the text accompanying an image, drops every attachment
after the first, and stores the raw ``file://`` path as its run preview and
remembered session message.
"""

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from agent.tools.scheduler import integration
from bridge.reply import Reply, ReplyType
from channel.slack.slack_channel import SlackChannel
from channel.weixin import weixin_channel


def _slack_channel():
    posted, uploads = [], []
    ch = SlackChannel.__wrapped__.__new__(SlackChannel.__wrapped__)
    ch._client = SimpleNamespace(
        chat_postMessage=lambda **kw: posted.append(kw),
        files_upload_v2=lambda **kw: uploads.append(kw),
    )
    return ch, posted, uploads


def _weixin_channel():
    cls = weixin_channel.WeixinChannel.__wrapped__
    ch = cls.__new__(cls)
    ch._context_tokens = {"user-1": "ctx-token"}
    ch._context_tokens_lock = threading.Lock()
    ch._persist_context_tokens_locked = lambda: None
    ch.api = MagicMock()
    ch.api.send_text.return_value = {"ret": 0}
    ch.api.send_image_item.return_value = {"ret": 0}
    ch.api.send_file_item.return_value = {"ret": 0}
    ch._resolve_media = lambda path: (path, False)
    return ch


def _image_with_extra():
    reply = Reply(ReplyType.IMAGE_URL, "file:///tmp/chart.png")
    reply.text_content = "Revenue rose 12% today."
    extra = Reply(ReplyType.FILE, "file:///tmp/details.pdf")
    extra.file_name = "details.pdf"
    reply.extra_replies = [extra]
    return reply


def test_skill_call_delivers_image_text_extra_files_and_readable_summary_on_slack(monkeypatch):
    monkeypatch.setattr(integration.time, "sleep", lambda *_a, **_k: None)
    ch, posted, uploads = _slack_channel()
    bridge = SimpleNamespace(agent_reply=lambda *a, **k: _image_with_extra())
    task = {
        "id": "job-1",
        "action": {
            "type": "skill_call",
            "call_name": "daily_metrics",
            "receiver": "C0123",
            "channel_type": "slack",
            "result_prefix": "Morning digest",
        },
    }
    sink = {}
    remembered = []

    with patch.object(integration, "_resolve_delivery_channel", return_value=ch), \
            patch.object(integration, "_remember_delivered_output",
                         side_effect=lambda *a, **k: remembered.append(a[3])):
        ok = integration._execute_skill_call(task, bridge, "agent-1", output_sink=sink)

    assert ok is True
    assert [m["text"] for m in posted] == ["Morning digest\n\nRevenue rose 12% today."]
    assert [u["file"] for u in uploads] == ["/tmp/chart.png", "/tmp/details.pdf"]
    assert sink["preview"] == "Morning digest\n\nRevenue rose 12% today."
    assert remembered == ["Morning digest\n\nRevenue rose 12% today."]


def test_inline_agent_task_delivers_image_text_and_extra_files_on_weixin(monkeypatch):
    monkeypatch.setattr(integration.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(weixin_channel.time, "sleep", lambda *_a, **_k: None)
    ch = _weixin_channel()
    bridge = SimpleNamespace(agent_reply=lambda *a, **k: _image_with_extra())
    task = {
        "id": "job-2",
        "action": {
            "type": "agent_task",
            "task_description": "send chart and pdf",
            "receiver": "user-1",
            "channel_type": "weixin",
        },
    }
    sink = {}
    remembered = []
    upload_stub = {
        "encrypt_query_param": "q", "aes_key_b64": "k", "ciphertext_size": 1, "raw_size": 1,
    }

    with patch.object(integration, "_resolve_delivery_channel", return_value=ch), \
            patch.object(integration, "_task_permission_mode", return_value="auto"), \
            patch.object(integration, "_remember_delivered_output",
                         side_effect=lambda *a, **k: remembered.append(a[3])), \
            patch.object(weixin_channel, "upload_media_to_cdn", lambda *a, **k: dict(upload_stub)):
        ok = integration._execute_agent_task(task, bridge, "agent-1", output_sink=sink)

    assert ok is True
    ch.api.send_text.assert_called_once()
    assert ch.api.send_text.call_args.kwargs.get("text") == "Revenue rose 12% today." or (
        len(ch.api.send_text.call_args.args) >= 2 and ch.api.send_text.call_args.args[1] == "Revenue rose 12% today."
    )
    assert ch.api.send_image_item.call_count == 1
    assert ch.api.send_file_item.call_count == 1
    assert sink["preview"] == "Revenue rose 12% today."
    assert remembered == ["Revenue rose 12% today."]


def test_console_only_agent_task_uses_media_text_content_as_preview():
    bridge = SimpleNamespace(agent_reply=lambda *a, **k: _image_with_extra())
    task = {
        "id": "job-3",
        "action": {
            "type": "agent_task",
            "task_description": "chart",
            "channel_type": "web",
            "receiver": "",
        },
    }
    sink = {}

    with patch.object(integration, "_task_permission_mode", return_value="auto"):
        ok = integration._execute_agent_task(task, bridge, "agent-1", output_sink=sink)

    assert ok is True
    assert sink["preview"] == "Revenue rose 12% today."


def test_failed_image_caption_stops_before_uploading_image(monkeypatch):
    monkeypatch.setattr(integration.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(integration, "_DELIVERY_RETRY_DELAYS", (0,))
    seen = []

    class _Channel:
        def send(self, reply, context):
            seen.append(reply.type)
            raise RuntimeError("channel down")

    reply = _image_with_extra()
    sink = {}
    ok = integration._deliver_result(_Channel(), reply, {"receiver": "u1"}, {"id": "t1"}, sink)

    assert ok is False
    assert seen == [ReplyType.TEXT, ReplyType.TEXT]
    assert "channel down" in sink["delivery_error"]


def test_failed_primary_image_still_attempts_extra_attachment(monkeypatch):
    monkeypatch.setattr(integration.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(integration, "_DELIVERY_RETRY_DELAYS", (0,))
    seen = []

    class _Channel:
        def send(self, reply, context):
            seen.append((reply.type, reply.content))
            if reply.type == ReplyType.IMAGE_URL:
                raise RuntimeError("image too large")

    reply = _image_with_extra()
    sink = {}
    ok = integration._deliver_result(_Channel(), reply, {"receiver": "u1"}, {"id": "t1"}, sink)

    assert ok is False
    assert "image too large" in sink["delivery_error"]
    assert seen == [
        (ReplyType.TEXT, "Revenue rose 12% today."),
        (ReplyType.IMAGE_URL, "file:///tmp/chart.png"),
        (ReplyType.IMAGE_URL, "file:///tmp/chart.png"),
        (ReplyType.FILE, "file:///tmp/details.pdf"),
    ]


def test_image_without_text_sends_only_image_and_keeps_content_preview(monkeypatch):
    monkeypatch.setattr(integration.time, "sleep", lambda *_a, **_k: None)
    ch, posted, uploads = _slack_channel()
    reply = Reply(ReplyType.IMAGE_URL, "file:///tmp/only.png")
    reply.text_content = "   "
    bridge = SimpleNamespace(agent_reply=lambda *a, **k: reply)
    task = {
        "id": "job-4",
        "action": {
            "type": "skill_call",
            "call_name": "snap",
            "receiver": "C0123",
            "channel_type": "slack",
        },
    }
    sink = {}

    with patch.object(integration, "_resolve_delivery_channel", return_value=ch), \
            patch.object(integration, "_remember_delivered_output", lambda *a, **k: None):
        ok = integration._execute_skill_call(task, bridge, "agent-1", output_sink=sink)

    assert ok is True
    assert posted == []
    assert [u["file"] for u in uploads] == ["/tmp/only.png"]
    assert sink["preview"] == "file:///tmp/only.png"
