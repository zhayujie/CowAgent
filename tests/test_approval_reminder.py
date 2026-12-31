# encoding:utf-8
"""Buttons of a pending approval under a reply about its task."""

import json

import pytest

import config
from agent.guest import contacts
from agent.task import approval as approvals
from agent.task import reminder
from agent.task import store as st
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.chat_channel import ChatChannel
from channel.feishu import feishu_approval_card as card


@pytest.fixture
def pending(tmp_path, monkeypatch):
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setitem(config.conf(), "agent_workspace", str(tmp_path / "ws"))
    monkeypatch.setattr(contacts, "_policies", None)
    # A click here is allowed to settle; who may is covered by the card tests.
    monkeypatch.setattr(contacts, "control_scope", lambda access: contacts.CONTROL_ANY)
    # Or a click resumes the task on a thread that outlives its test.
    monkeypatch.setattr(approvals, "_carry_out", lambda *args: None)
    monkeypatch.setattr(st, "_store", st.TaskStore(str(tmp_path / "tasks.db")))
    store = st.get_task_store()
    origin = {"channel_type": "feishu", "receiver": "oc_1", "instance_id": "bot"}
    # Task and approval numbers differ, so a mix-up shows.
    store.create_task(title="Other", prompt="p")
    task = store.create_task(title="Ship it", prompt="p", origin=origin)
    approval = store.create_approval(task_id=task["id"], label="Merge?", summary="long details", origin=origin)
    return task, approval


def test_only_references_from_the_approvals_chat_match(pending):
    task, approval = pending
    tid, aid = task["id"], approval["id"]

    def found(text="", ids=(), receiver="oc_1", instance="bot"):
        return [a["id"] for a, _, _ in reminder.pending_for_reply([text], ids, "feishu", receiver, instance)]

    for text in (f"任务 #{tid} 还在等", f"Task #{tid}", f"https://x.test/task/{tid}", f"待审批 #{tid}"):
        assert found(text) == [aid], text
    assert found(ids=[tid]) == [aid]
    assert found(f"PR #{tid}") == []
    assert found(f"任务 #{tid}", receiver="oc_2") == []
    assert found(f"任务 #{tid}", instance="other") == []
    st.get_task_store().decide_approval(aid, st.APPROVED)
    assert found(f"任务 #{tid}") == []


def test_reply_gets_buttons_or_a_line(pending):
    task, approval = pending

    class Channel(ChatChannel):
        def __init__(self):
            self.sent = []

        def send(self, reply, context):
            self.sent.append((reply.content, context.get("feishu_streamed")))

    def remind(channel):
        context = Context(ContextType.TEXT, "进度？", kwargs={
            "channel_type": "feishu", "receiver": "oc_1", "instance_id": "bot",
            "feishu_streamed": True, "task_refs": {task["id"]}})
        channel._remind_approvals(context, channel._pending_reminders(context, Reply(ReplyType.TEXT, "在等你")))

    plain = Channel()
    remind(plain)
    assert f"通过 {task['id']}" in plain.sent[0][0] or f"approve {task['id']}" in plain.sent[0][0]
    assert plain.sent[0][1] is False

    joined = Channel()
    joined.attach_approval = lambda context, a, t: True
    remind(joined)
    assert joined.sent == []

    buttons, shown = Channel(), []
    buttons.send_approval_card = lambda a, t, place, brief: shown.append((a["id"], brief)) or True
    remind(buttons)
    assert shown == [(approval["id"], True)] and buttons.sent == []


def test_brief_card_has_no_details_before_or_after(pending):
    task, approval = pending
    brief = card.build_pending_card(approval, task, "oc_1", brief=True)
    assert "long details" not in json.dumps(brief)
    assert f"#{task['id']}" in brief["header"]["title"]["content"]
    assert f"#{approval['id']}" not in brief["header"]["title"]["content"]
    value = brief["body"]["elements"][0]["elements"][1]["columns"][0]["elements"][0]["behaviors"][0]["value"]
    assert value["brief"] is True
    done = card.handle_action(card.parse_action({"value": value}), {"oc_1"}, "bot", brief=True)
    assert done["card"] and "long details" not in json.dumps(done)


def test_a_click_in_a_reply_card_replaces_only_the_buttons(pending):
    task, approval = pending
    form = card.build_attached_form(approval, task, "oc_1", "card1")
    button = form["elements"][2]["columns"][0]["elements"][0]
    value = button["behaviors"][0]["value"]
    assert value["card_id"] == "card1" and "long details" not in json.dumps(form)

    action = {"value": value, "form_value": {f"note_{approval['id']}": "go"}}
    done = card.handle_action(card.parse_action(action), {"oc_1"}, "bot", brief=True, attached=True)

    assert "card" not in done, done
    assert "element" in done, done
    assert done["element"]["element_id"] == form["element_id"]
    assert "go" in done["element"]["text"]["content"]
