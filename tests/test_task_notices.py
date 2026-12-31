# encoding:utf-8
"""Task notices: numbered headings, quoting the asking message, files first."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from agent.task import notify, runner
from agent.task import store as st
from agent.task.commands import quoted_approval, quoted_task
from agent.task.origin import delivery_context
from bridge.reply import Reply, ReplyType
from channel.feishu.feishu_approval_card import build_pending_card
from channel.feishu.feishu_message import FeishuMessage
from channel.feishu.feishu_static_card import build_text_delivery


def test_headings_stay_quotable_as_cards_and_in_parts():
    task = {"id": 12, "title": "report"}
    for text in (notify.done_text(task, "**r**"), notify.failed_text(task, "e"),
                 notify.created_heading(12, "report"), notify.noted_heading(12, "report") + "\nok"):
        kind, content = build_text_delivery(text)
        card = json.loads(content)
        # Keys out of order, as a fetched card may come.
        fetched = {"body": card["body"], "header": card["header"]}
        assert kind == "interactive" and quoted_task(FeishuMessage._card_text(fetched)) == 12
    card = build_pending_card({"id": 3, "task_id": 12, "label": "merge?"}, task, "u")
    text = FeishuMessage._card_text(card)
    assert "report" in text and quoted_approval(text) == ("12", False)

    parts = notify.split_notice(notify.done_text(task, "line\n" * 900), "discord")
    assert len(parts) > 1 and all(quoted_task(p) == 12 and len(p.encode()) <= 1900 for p in parts)


def test_notices_quote_the_asking_message_only_in_its_chat():
    origin = {"channel_type": "feishu", "receiver": "g", "quote": {"msg_id": "om_1", "receiver": "g"}}
    assert delivery_context(origin).get("reply_to_msg_id") == "om_1"
    assert delivery_context(dict(origin, receiver="other")).get("reply_to_msg_id") is None


def test_an_unfinished_round_sends_its_files_before_the_notice(tmp_path):
    store = st.TaskStore(str(tmp_path / "tasks.db"))
    sent = []
    origin = {"channel_type": "feishu", "receiver": "g", "session_id": "a:g"}
    with patch.object(st, "_store", store), \
            patch("agent.task.origin.send_to_origin", lambda o, r: sent.append(r.type)), \
            patch("agent.task.notify.notify_task_failed", lambda *a: sent.append("notice")):
        store.create_task("report", "write it", origin=origin)
        task, = store.claim_next(1)
        reply = Reply(ReplyType.ERROR, "boom")
        reply.extra_replies = [Reply(ReplyType.FILE, "file:///tmp/a.txt")]
        runner.TaskRunner()._finish(task, reply)
    assert sent == [ReplyType.FILE, "notice"]


def test_approval_sends_files_first_and_only_once(tmp_path):
    from agent.tools.task.request_approval import RequestApprovalTool

    files = [{"path": "/tmp/a.png", "file_type": "image"}]
    agent = SimpleNamespace(stream_executor=SimpleNamespace(files_to_send=files))
    bridge = SimpleNamespace(_create_file_reply=lambda f, text: Reply(ReplyType.IMAGE_URL, f["path"]))
    sent = []
    with patch.object(runner, "_bridge_ref", bridge), \
            patch("agent.task.origin.send_to_origin", lambda o, r: sent.append(r.content)):
        RequestApprovalTool._send_files_first(
            agent, {}, {"id": 1, "origin": {"channel_type": "feishu", "receiver": "g"}})
    assert sent == ["/tmp/a.png"] and files == []
