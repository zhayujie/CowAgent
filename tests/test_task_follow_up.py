# encoding:utf-8
"""Following a task up: queue order, restarts, quoted replies and task links."""

import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from agent.task import store as st
from agent.task.commands import own_text, quoted_approval, quoted_task, try_forward, try_handle
from agent.tools.task.task import follow_text
from bridge.context import Context, ContextType


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


def _on():
    return patch("config.conf", return_value={"task": {"enabled": True}})


_FEISHU = {"channel_type": "feishu", "receiver": "u1"}


# --- queue order and restarts -----------------------------------------------------

def test_follow_ups_claim_before_new_tasks(store):
    fresh = store.create_task("new", "p")
    followed = store.create_task("old", "p")
    store.update_task(followed["id"], run_count=1)
    assert [t["id"] for t in store.claim_next(1)] == [followed["id"]]
    assert [t["id"] for t in store.claim_next(1)] == [fresh["id"]]


def test_excluded_follow_up_does_not_use_a_slot(store):
    running = store.create_task("running", "p")
    store.claim_next(1)
    first = store.create_task("first", "p")
    second = store.create_task("second", "p")
    fresh = store.create_task("new", "p")
    store.update_task(first["id"], run_count=1)

    claimed = store.claim_next(1, exclude_ids={first["id"], running["id"]})
    assert [task["id"] for task in claimed] == [second["id"]]
    assert store.get_task(first["id"])["run_count"] == 1
    assert [task["id"] for task in store.claim_next(2)] == [first["id"], fresh["id"]]


@pytest.mark.parametrize("missing", [False, True], ids=["read-error", "missing-row"])
def test_failed_claim_readback_leaves_the_whole_batch_queued(store, missing):
    first, second = [store.create_task(name, "do it") for name in ("a", "b")]
    decode = store._task_row

    def read_task(row):
        if row["id"] == second["id"]:
            if missing:
                return None
            raise sqlite3.OperationalError("read failed")
        return decode(row)

    with patch.object(store, "_task_row", side_effect=read_task):
        with pytest.raises(RuntimeError if missing else sqlite3.OperationalError):
            store.claim_next(2)

    assert [store.get_task(t["id"]) for t in (first, second)] == [first, second]
    claimed = store.claim_next(2)
    assert [t["id"] for t in claimed] == [first["id"], second["id"]]
    assert all(t["status"] == st.RUNNING and t["run_count"] == 1 for t in claimed)
    assert store.claim_next(2) == []


def test_restart_requeues_with_a_recovery_note(store):
    from agent.task import runner as runner_mod

    first = store.create_task("first", "write the report")
    later = store.create_task("later", "p")
    store.claim_next(2)
    store.update_task(later["id"], run_count=3)
    with patch.object(runner_mod.threading, "Thread", MagicMock()):
        runner_mod.TaskRunner().start()

    first, later = store.get_task(first["id"]), store.get_task(later["id"])
    assert first["status"] == later["status"] == st.QUEUED
    note = runner_mod._recovery_note(later)
    assert later["pending_input"] == note
    # A first round may have stored nothing yet, so its brief comes again.
    assert first["pending_input"].endswith(note) and "write the report" in first["pending_input"]
    assert first["pending_display"].startswith("↻")


@pytest.mark.parametrize("stored", [False, True], ids=["before-persist", "after-persist"])
def test_restart_only_recovers_input_missing_from_the_transcript(store, tmp_path, monkeypatch, stored):
    from agent.memory.conversation_store import ConversationStore
    from agent.task import runner
    from bridge.agent_bridge import AgentBridge

    history = ConversationStore(tmp_path / "history.db")
    task_id = store.create_task("report", "write it")["id"]
    store.claim_next(1)
    store.append_pending_input(task_id, "include totals", "Totals")
    store.complete_round(task_id, "draft")
    task, = store.claim_next(1)

    class Interrupted(BaseException):
        pass

    def reply(prompt, context, on_event):
        assert prompt == "include totals"
        run_id, token, ledger = AgentBridge._begin_run(bridge, task["session_id"], "main", context)
        try:
            if stored:
                assert AgentBridge._pre_persist_user_message(bridge, task["session_id"], prompt,
                                                             context, False, "main")
        finally:
            AgentBridge._end_run(bridge, ledger, run_id, token, "error")
        store.append_pending_input(task_id, "add dates", "Dates")
        raise Interrupted

    bridge = SimpleNamespace(agent_reply=reply, get_conversation_store=lambda agent_id: history)
    monkeypatch.setattr(runner, "_bridge_ref", bridge)
    monkeypatch.setattr("agent.task.origin.serving_web_channel", lambda: None)
    with pytest.raises(Interrupted):
        runner.TaskRunner()._run(task, "main", "token")

    reopened = st.TaskStore(store.db_path)
    monkeypatch.setattr(st, "_store", reopened)
    with patch.object(runner.threading, "Thread", MagicMock()):
        runner.TaskRunner().start()

    recovered, = reopened.claim_next(1)
    text, display = reopened.take_pending_input(task_id)
    note = runner._recovery_note(recovered)
    expected = ["add dates", note] if stored else ["include totals", "add dates", note]
    assert text == "\n\n".join(expected)
    assert display.split("\n\n")[:-1] == (["Dates"] if stored else ["Totals", "Dates"])
    assert reopened.take_pending_input(task_id) == ("", "")
    history.close_thread_connection()


@pytest.mark.parametrize("finish", ["done", "cancel", "stopping"])
def test_finished_round_does_not_restore_old_input_on_a_later_restart(store, finish):
    task_id = store.create_task("report", "write it")["id"]
    store.claim_next(1)
    store.append_pending_input(task_id, "first")
    assert store.take_pending_input(task_id, "run1") == ("first", "first")
    assert "claimed_input" not in store.get_task(task_id)
    if finish == "done":
        store.complete_round(task_id, "ok")
    elif finish == "cancel":
        store.update_task(task_id, status=st.CANCELLED)
    else:
        store.update_task(task_id, status=st.STOPPING)
        assert store.requeue_interrupted() == 0

    store.append_pending_input(task_id, "second", reopen_finished=True)
    store.claim_next(1)
    assert store.requeue_interrupted() == 1
    assert store.take_pending_input(task_id) == ("second", "second")


# --- quote replies ------------------------------------------------------------------

def test_quoted_approval_cards_are_recognized():
    assert quoted_approval("【待审批 #3】任务 #12「周报」要执行：推送代码") == ("3", True)
    assert quoted_approval("[Approval #4] Task #12 \"report\" wants to: Push code") == ("4", True)
    assert quoted_approval("bot | 【待审批 #5】任务 #12「周报」要执行：删除文件") == ("5", True)
    assert quoted_approval("【任务 #12 待审批】「周报」请你确认：推送代码") == ("12", False)
    assert quoted_approval("任务 #12.2 待审批 · 推送代码") == ("12.2", False)
    assert quoted_approval("【任务 #12 已完成】周报") is None
    assert quoted_approval("今天天气不错，待审批 #12 呢") is None


def test_own_text_drops_the_quote_block():
    quoted = "【任务 #12 已完成】周报"
    assert own_text(f"[引用: {quoted}]\n加个图表", quoted) == "加个图表"
    assert own_text(f"[Quoted message]\n{quoted}\n[/Quoted message]\n\n加个图表", quoted) == "加个图表"
    assert own_text("加个图表", "") == "加个图表"


def test_quoting_a_task_notice_is_not_an_approval_decision(store):
    task = store.create_task("周报", "p", source=st.SOURCE_CHAT, origin=dict(_FEISHU))
    store.update_task(task["id"], status=st.DONE, result="r")
    quoted = f"【任务 #{task['id']} 已完成】周报\n\nr"
    text = f"[Quoted message]\n{quoted}\n[/Quoted message]\n\n加个图表"
    with _on(), patch("agent.task.runner.reply_to_task") as reply:
        assert try_handle(text, "feishu", "u1", quoted=quoted) is None
        assert try_handle(f"[引用: {quoted}]\n这个结果什么意思", "feishu", "u1", quoted=quoted) is None
        reply.assert_not_called()


def _quoted_reply(quoted, words, channel_type="feishu"):
    wrapper = "[引用: {}]\n" if channel_type == "weixin" else "[Quoted message]\n{}\n[/Quoted message]\n\n"
    return wrapper.format(quoted) + words


def test_quoted_task_notices_are_recognized_only_by_their_heading():
    from agent.task.notify import done_text, failed_text

    task = {"id": 25, "title": "周报"}
    for lang in ("zh", "en"):
        with patch("common.i18n.get_language", return_value=lang):
            for notice in (done_text(task, "r", quote_hint=True), failed_text(task, "boom")):
                assert quoted_task(notice, "feishu") == 25, notice
    for other in ("进展见下。【任务 #25 已完成】", "任务 #25 做完了", "【待审批 #25】任务 #3",
                  "see [Task #25 done]", "周报 | 【任务 #25 已完成】"):
        assert quoted_task(other, "feishu") is None, other
    assert quoted_task("Cow | 【任务 #25 已完成】周报", "weixin") == 25


def test_quoted_reply_goes_straight_to_its_task(store):
    for channel_type in ("feishu", "weixin"):
        origin = {"channel_type": channel_type, "receiver": "u1"}
        task = store.create_task("周报", "p", source=st.SOURCE_CHAT, origin=origin)
        store.update_task(task["id"], status=st.DONE, result="r")
        quoted = f"【任务 #{task['id']} 已完成】周报\n\nr"
        with patch("agent.task.runner.wake_runner"):
            receipt = try_forward(_quoted_reply(quoted, "加个图表", channel_type), origin, quoted=quoted)
        assert receipt == follow_text("reopened", task["id"])
        assert store.take_pending_input(task["id"])[0] == "加个图表"


def test_quoted_reply_left_to_the_agent(store):
    chat = store.create_task("t", "p", source=st.SOURCE_CHAT, origin=dict(_FEISHU))["id"]
    scheduled = store.create_task("s", "p", source=st.SOURCE_SCHEDULE, origin=dict(_FEISHU))["id"]

    def forward(task_id, words, conversation=_FEISHU):
        quoted = f"【任务 #{task_id} 已完成】t"
        return try_forward(_quoted_reply(quoted, words), conversation, quoted=quoted)

    cases = {
        "schedule run": (scheduled, "go on"), "no such task": (999, "go on"),
        "another chat": (chat, "go on", {**_FEISHU, "receiver": "u2"}),
        "another channel": (chat, "go on", {**_FEISHU, "channel_type": "weixin"}),
        "empty": (chat, "  "), "slash command": (chat, "/status"), "hash command": (chat, "#help"),
        "image": (chat, "看这个\n[图片: /tmp/a.png]"), "file": (chat, "改一下\n[文件: /tmp/a.pdf]"),
        "failed download": (chat, "看\n[图片下载失败: k]"),
    }
    with patch("agent.task.runner.reply_to_task", return_value="queued") as reply:
        for name, args in cases.items():
            assert forward(*args) is None, name
        with patch("agent.plugin.before_tool", return_value="no"):
            assert forward(chat, "go on") is None
        reply.assert_not_called()
    with patch("agent.task.runner.reply_to_task", return_value=None):
        assert forward(chat, "go on") is None


def test_only_senders_who_may_use_the_agent_reach_a_task(store):
    from agent.guest import contacts
    from channel.chat_channel import ChatChannel

    task_id = store.create_task("t", "p", source=st.SOURCE_CHAT, origin=dict(_FEISHU))["id"]
    quoted = f"【任务 #{task_id} 已完成】t"
    channel = ChatChannel.__new__(ChatChannel)
    for role, forwarded in ((contacts.MEMBER, True), (contacts.ADMIN, True),
                            (contacts.GUEST, False), (contacts.BLOCKED, False)):
        context = Context(ContextType.TEXT, _quoted_reply(quoted, "go on"))
        context.kwargs = {**_FEISHU, "session_id": "u1", "access": contacts.Access(role=role),
                          "msg": SimpleNamespace(quoted_content=quoted)}
        with patch("agent.task.runner.reply_to_task", return_value="queued") as reply, \
                patch.object(contacts, "answer_as_guest", return_value=None):
            channel._generate_reply(context)
        assert reply.called is forwarded, role


def test_quoting_an_approval_card_names_the_approval(store):
    first = store.create_approval(0, "a", session_id="s", origin=dict(_FEISHU))
    second = store.create_approval(0, "b", session_id="s", origin=dict(_FEISHU))
    quoted = f"【待审批 #{second['id']}】请你确认：b"
    with _on(), patch("agent.task.approval.decide") as decide:
        assert try_handle(f"[引用: {quoted}]\n通过", "weixin", "u1", quoted=quoted) is None
        assert try_handle(f"[引用: {quoted}]\n通过", "feishu", "u1", quoted=quoted)
        decide.assert_called_once()
        assert decide.call_args.args[0] == second["id"]
        # Free text under an approval card is not a decision; the agent reads it.
        assert try_handle(f"[引用: {quoted}]\n这是什么意思", "feishu", "u1", quoted=quoted) is None
    assert first["id"] != second["id"]


def test_rejecting_a_quoted_approval_card_carries_the_note(store):
    appr = store.create_approval(0, "推送前确认", session_id="s", origin=dict(_FEISHU))
    quoted = f"【待审批 #{appr['id']}】请你确认：推送前确认"
    with _on(), patch("agent.task.approval.decide") as decide:
        assert try_handle(f"[引用: {quoted}]\n驳回 先跑测试", "feishu", "u1", quoted=quoted)
        decide.assert_called_once_with(appr["id"], "reject", note="先跑测试", via="feishu", choice=None,
                                            member=None)
        # Under a quoted card, an everyday word is a decision too.
        assert try_handle(f"[引用: {quoted}]\n同意", "feishu", "u1", quoted=quoted)


def test_quote_hint_only_where_quotes_reach_the_task():
    from agent.task.notify import can_quote_reply, done_text

    chat = {"id": 1, "title": "t", "source": st.SOURCE_CHAT, "origin": {"channel_type": "weixin"}}
    assert can_quote_reply(chat)
    assert not can_quote_reply({**chat, "origin": {"channel_type": "dingtalk"}})
    assert not can_quote_reply({**chat, "source": st.SOURCE_SCHEDULE})
    assert done_text(chat, "r", quote_hint=True) != done_text(chat, "r")


def test_feishu_card_quote_reads_its_markdown():
    from channel.feishu.feishu_message import FeishuMessage
    from channel.feishu.feishu_static_card import build_markdown_card

    msg = FeishuMessage.__new__(FeishuMessage)
    card = build_markdown_card("【任务 #5 已完成】周报\n\n**要点**")
    item = {"msg_type": "interactive", "body": {"content": json.dumps(card, ensure_ascii=False)}}
    quoted = msg._extract_quoted_content(item, "om_parent")
    assert quoted["text"].startswith("【任务 #5 已完成】")
    assert quoted["attachments"] == []
    empty = {"msg_type": "interactive", "body": {"content": "{}"}}
    assert msg._extract_quoted_content(empty, "om_parent")["text"] == ""


def test_feishu_raw_card_quote_starts_with_the_heading():
    from channel.feishu.feishu_message import FeishuMessage

    def plain(text):
        return {"tag": "plain_text", "property": {"content": text}}

    # The shape raw_card_content returns a sent Markdown card in.
    card = {"body": {"tag": "body", "property": {"elements": [{"tag": "markdown", "property": {
        "elements": [plain("【任务 #5 已完成】周报"), {"tag": "br"}, plain("要点")]}}]}}}
    content = json.dumps({"json_card": json.dumps(card, ensure_ascii=False), "card_schema": 2})
    item = {"msg_type": "interactive", "body": {"content": content}}
    quoted = FeishuMessage.__new__(FeishuMessage)._extract_quoted_content(item, "om_parent")["text"]
    assert quoted == "【任务 #5 已完成】周报\n要点"
    assert quoted_task(quoted, "feishu") == 5


def test_weixin_keeps_the_quote_apart():
    from channel.weixin.weixin_message import ITEM_TEXT, WeixinMessage

    msg = WeixinMessage({"from_user_id": "u1", "item_list": [{
        "type": ITEM_TEXT, "text_item": {"text": "加个图表"},
        "ref_msg": {"message_item": {"type": ITEM_TEXT, "text_item": {"text": "【任务 #7 已完成】周报"}}},
    }]})
    assert msg.quoted_content == "【任务 #7 已完成】周报"
    assert own_text(msg.content, msg.quoted_content) == "加个图表"


# --- links --------------------------------------------------------------------------

def test_task_create_links_the_new_task(store):
    from agent.tools.task.task import TaskTool

    tool = TaskTool()
    tool.context = SimpleNamespace(_current_context=None, messages=[], messages_lock=MagicMock(),
                                   _current_agent_id="")
    with _on(), patch("agent.task.runner.wake_runner"):
        result = tool.execute({"action": "create", "title": "周报", "prompt": "整理本周周报"})
    task_id = store.list_tasks()[0]["id"]
    assert f"(#task-{task_id})" in result.display
    assert f"#{task_id}" in result.result


def test_task_runs_with_the_conversations_permission_mode(store):
    from agent.task import runner
    from agent.tools.task.task import TaskTool
    from bridge.reply import Reply, ReplyType

    def created_with(mode):
        tool = TaskTool()
        tool.context = SimpleNamespace(_current_context=None, messages=[], messages_lock=MagicMock(),
                                       _current_agent_id="", permission_mode=mode)
        with _on(), patch("agent.task.runner.wake_runner"):
            tool.execute({"action": "create", "prompt": "整理本周周报"})
        return store.list_tasks()[0]

    seen = []

    def reply(prompt, context=None, on_event=None):
        seen.append(context.get("delegated_permission_mode"))
        return Reply(ReplyType.TEXT, "ok")

    with patch("agent.task.origin.serving_web_channel", return_value=None), \
            patch.object(runner, "_bridge_ref", SimpleNamespace(agent_reply=reply)):
        task = created_with("read-only")
        assert task["origin"]["permission_mode"] == "read-only"
        runner._run_agent(task, "", "prompt", "tok")
        task = created_with(None)
        assert "permission_mode" not in task["origin"]
        runner._run_agent(task, "", "prompt", "tok2")
    assert seen == ["read-only", None]


def test_web_results_link_the_task_heading():
    from agent.task.notify import done_heading

    assert "(#task-3)" in done_heading(3, "t", link=True)
    assert "#task-" not in done_heading(3, "t")


@pytest.mark.parametrize("step_limit", [0, 5])
def test_reply_as_the_result_is_prepared_runs_another_round(store, monkeypatch, step_limit):
    from agent.protocol.steer import SteerResult, SteerStatus
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    task_id = store.create_task("report", "write it")["id"]
    task, = store.claim_next(1)
    bridge = SimpleNamespace(steer_session=lambda *args: SteerResult(SteerStatus.INACTIVE))
    monkeypatch.setattr(runner, "_bridge_ref", bridge)
    original = runner._reply_text

    def reply_arrives(reply):
        assert runner.reply_to_task(task_id, "include totals") == "queued"
        return original(reply)

    monkeypatch.setattr(runner, "_reply_text", reply_arrives)
    with patch.object(runner, "deliver_result") as deliver:
        runner.TaskRunner()._finish(task, Reply(ReplyType.TEXT, "first draft"), step_limit=step_limit)
    assert [task["id"] for task in store.claim_next(1)] == [task_id]
    assert store.take_pending_input(task_id) == ("include totals", "include totals")
    assert store.take_pending_input(task_id) == ("", "")
    deliver.assert_not_called()


def test_task_finishing_during_steering_reopens_for_follow_up(store, monkeypatch):
    from agent.protocol.steer import SteerResult, SteerStatus
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    task_id = store.create_task("report", "write it")["id"]
    task, = store.claim_next(1)

    def finish_before_append(*args):
        runner.TaskRunner()._finish(task, Reply(ReplyType.TEXT, "first draft"))
        return SteerResult(SteerStatus.INACTIVE)

    monkeypatch.setattr(runner, "_bridge_ref", SimpleNamespace(steer_session=finish_before_append))
    with patch.object(runner, "deliver_result"), patch.object(runner, "wake_runner"):
        assert runner.reply_to_task(task_id, "include totals") == "reopened"
    assert [task["id"] for task in store.claim_next(1)] == [task_id]
    assert store.take_pending_input(task_id) == ("include totals", "include totals")


def test_queued_follow_up_survives_a_failed_round(store):
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    task_id = store.create_task("report", "write it")["id"]
    task, = store.claim_next(1)
    approval = store.create_approval(task_id, "old question", session_id=st.task_session_id(task_id))
    store.append_pending_input(task_id, "include totals")
    runner.TaskRunner()._finish(task, Reply(ReplyType.ERROR, "provider unavailable"))
    assert store.get_approval(approval["id"])["status"] == st.EXPIRED
    assert [task["id"] for task in store.claim_next(1)] == [task_id]
    assert store.take_pending_input(task_id) == ("include totals", "include totals")


def test_a_step_limit_cut_keeps_its_reply_as_the_result(store):
    """Master keeps where a cut-off run stopped as its result (see _fail)."""
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    task_id = store.create_task("report", "write it")["id"]
    task, = store.claim_next(1)
    with patch.object(runner, "deliver_result") as deliver:
        runner.TaskRunner()._finish(task, Reply(ReplyType.TEXT, "half done"), step_limit=5)
    task = store.get_task(task_id)
    assert task["status"] == st.FAILED and task["error_kind"] == st.ERROR_STEP_LIMIT
    assert "half done" not in task["error"]
    assert task["result"] == "half done"
    deliver.assert_not_called()


def test_a_reopened_task_drops_the_step_limit_mark(store):
    """Carrying a cut-off task on clears the mark that pointed at the setting."""
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    task_id = store.create_task("report", "write it")["id"]
    task, = store.claim_next(1)
    with patch.object(runner, "deliver_result"):
        runner.TaskRunner()._finish(task, Reply(ReplyType.TEXT, "half done"), step_limit=5)
    assert store.get_task(task_id)["error_kind"] == st.ERROR_STEP_LIMIT
    assert runner.reply_to_task(task_id, "carry on") == "reopened"
    task = store.get_task(task_id)
    assert task["status"] == st.QUEUED
    assert task["error"] == "" and task["error_kind"] == ""


def test_a_crashed_round_leaves_the_earlier_result_alone(store):
    """A round that said nothing (result=None) does not wipe the last result."""
    from agent.task import runner

    task_id = store.create_task("report", "write it")["id"]
    store.claim_next(1)
    store.update_task(task_id, status=st.QUEUED, run_count=1, result="first draft")
    store.claim_next(1)
    runner.TaskRunner()._fail(task_id, "provider unavailable")
    task = store.get_task(task_id)
    assert task["status"] == st.FAILED and task["error"] == "provider unavailable"
    assert task["result"] == "first draft" and task["error_kind"] == ""


def test_a_follow_up_carries_its_attachments(store, tmp_path):
    """Files sent with a follow-up reach the task as the chat's reference lines."""
    from channel.web.api import tasks as api

    task_id = store.create_task("report", "write it")["id"]
    (tmp_path / "notes").mkdir()
    body = {"message": "use these", "attachments": [
        {"file_type": "image", "file_path": "/up/shot.png"},
        {"file_type": "workspace_ref", "file_path": "notes"},
        {"file_type": "file", "file_path": ""},
    ]}
    with patch.object(api, "_require_auth"), patch.object(api.web, "header"), \
            patch.object(api.web, "data", return_value=json.dumps(body).encode()), \
            patch.object(api, "_get_workspace_root", return_value=str(tmp_path)), \
            patch("agent.task.runner.reply_to_task", return_value="queued") as reply:
        assert json.loads(api.TaskActionHandler().POST(str(task_id), "reply"))["mode"] == "queued"
    message = reply.call_args.args[1]
    assert message.splitlines()[0] == "use these"
    assert message.splitlines()[1].endswith(": /up/shot.png]")
    assert message.splitlines()[2].endswith(": notes]") and len(message.splitlines()) == 3
