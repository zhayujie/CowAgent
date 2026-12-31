# encoding:utf-8
"""Background tasks and approvals: store, decisions, chat replies."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.task import store as st
from agent.task.commands import parse


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


def _conf(enabled=True):
    return {"task": {"enabled": enabled}}


def _agent(session_id="s1", context=None):
    return SimpleNamespace(_current_session_id=session_id, _current_agent_id="a1",
                           _current_context=context)


# --- store -------------------------------------------------------------------

def test_claim_moves_queued_to_running_once(store):
    task = store.create_task("t", "do it")
    assert task["status"] == st.QUEUED
    assert task["session_id"] == st.task_session_id(task["id"])
    claimed = store.claim_next(5)
    assert [t["id"] for t in claimed] == [task["id"]]
    assert claimed[0]["status"] == st.RUNNING and claimed[0]["run_count"] == 1
    assert store.claim_next(5) == []


def test_guarded_update_refuses_wrong_state(store):
    task = store.create_task("t", "p")
    assert not store.update_task(task["id"], expect_status=[st.RUNNING], status=st.DONE)
    assert store.update_task(task["id"], expect_status=[st.QUEUED], status=st.CANCELLED)


def test_requeue_interrupted_keeps_waiting(store):
    a = store.create_task("a", "p")
    b = store.create_task("b", "p")
    store.claim_next(2)
    store.update_task(b["id"], status=st.WAITING)
    assert store.requeue_interrupted() == 1
    assert store.get_task(a["id"])["status"] == st.QUEUED
    assert store.get_task(b["id"])["status"] == st.WAITING


def test_restart_before_round_completion_waits_for_the_last_approval(store, monkeypatch):
    from agent.task import approval, runner

    task = store.create_task("report", "draft a report")
    tid = task["id"]
    store.claim_next(1)
    first, last = [store.create_approval(tid, label, session_id=task["session_id"])
                   for label in ("Review?", "Publish?")]
    store.append_pending_input(tid, "include totals", "Totals")

    # The cards reached disk, but complete_round never got to mark the task waiting.
    reopened = st.TaskStore(store.db_path)
    monkeypatch.setattr(st, "_store", reopened)
    with patch.object(runner.threading, "Thread"):
        runner.TaskRunner().start()
    assert reopened.get_task(tid)["status"] == st.WAITING
    assert reopened.claim_next(1) == []
    with patch.object(runner, "wake_runner") as wake:
        approval.decide(first["id"], "approve", background=False)
        assert reopened.claim_next(1) == []
        wake.assert_not_called()
        approval.decide(last["id"], "reject", note="revise first", background=False)
        wake.assert_called_once()
    resumed, = reopened.claim_next(1)
    assert resumed["id"] == tid and resumed["run_count"] == 2
    text, display = reopened.take_pending_input(tid)
    assert text.startswith("include totals\n\n" + runner._recovery_note(task))
    assert display.startswith("Totals\n\n↻")
    for part in ("Review?", "Publish?", "revise first"):
        assert text.count(part) == display.count(part) == 1
    assert reopened.take_pending_input(tid) == ("", "")


def test_pending_input_is_taken_once(store):
    task = store.create_task("t", "p")
    store.append_pending_input(task["id"], "one")
    store.append_pending_input(task["id"], "[Approval result] two", "Approved #2")
    assert store.take_pending_input(task["id"]) == ("one\n\n[Approval result] two", "one\n\nApproved #2")
    assert store.take_pending_input(task["id"]) == ("", "")


def test_older_database_gets_the_new_column(tmp_path):
    import sqlite3

    path = str(tmp_path / "tasks.db")
    conn = sqlite3.connect(path)
    conn.execute(st._SCHEMA[0])
    conn.commit()
    conn.close()
    st.TaskStore(path)
    st.TaskStore(path)
    conn = sqlite3.connect(path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
    conn.close()
    assert "pending_display" in columns


def test_same_pending_question_is_one_approval(store):
    first = store.create_approval(0, "Merge the PRs?", session_id="s")
    again = store.create_approval(0, "Merge the PRs?", "details", session_id="s")
    other = store.create_approval(0, "Send the email?", session_id="s")
    assert first.get("is_new") and not again.get("is_new") and other.get("is_new")
    assert first["id"] == again["id"]
    assert store.count_pending() == 2


def test_decision_settles_once(store):
    appr = store.create_approval(0, "Merge?", session_id="s")
    assert store.decide_approval(appr["id"], st.APPROVED, via="web")
    assert not store.decide_approval(appr["id"], st.REJECTED, via="web")
    assert store.recent_decision("s", "Merge?")["status"] == st.APPROVED
    assert store.recent_decision("s", "Other?") is None


# --- chat replies --------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("通过 5", ("approve", 5, "", None)),
    ("通过#5", ("approve", 5, "", None)),
    ("approve 12", ("approve", 12, "", None)),
    ("通过", ("approve", None, "", None)),
    ("同意 5", ("approve", 5, "", None)),
    ("驳回 5 改成明天发", ("reject", 5, "改成明天发", None)),
    ("reject 3", ("reject", 3, "", None)),
    ("驳回", ("reject", None, "", None)),
    ("通过 5 选 2", ("approve", 5, "", 1)),
    ("通过 选1", ("approve", None, "", 0)),
    ("approve 3 option 2", ("approve", 3, "", 1)),
])
def test_parse_decisions(text, expected):
    assert parse(text) == expected


@pytest.mark.parametrize("text", ["通过了吗", "通过率是多少", "驳回原因是什么", "ok", "hello", "同意", "拒绝"])
def test_parse_ignores_chat(text):
    assert parse(text) is None


def test_reply_only_reaches_own_approvals(store):
    from agent.task.commands import try_handle

    mine = store.create_approval(0, "Merge?", session_id="s",
                                 origin={"channel_type": "feishu", "receiver": "u1"})
    with patch("config.conf", return_value=_conf()), \
            patch("agent.task.approval.decide") as decide:
        assert try_handle("通过 %d" % mine["id"], "feishu", "u2") is None
        assert try_handle("通过 %d" % mine["id"], "feishu", "u1")
        decide.assert_called_once()
        assert try_handle("通过 %d" % mine["id"], "feishu", "u1") is not None


# --- decisions -------------------------------------------------------------------

@pytest.mark.parametrize("worker_first", [True, False])
def test_decision_during_round_survives_delayed_worker(store, worker_first):
    from agent.task import approval

    task = store.create_task("t", "p")
    tid = task["id"]
    store.claim_next(1)
    card = store.create_approval(tid, "Merge?", session_id=task["session_id"])
    with patch.object(approval, "threading") as threads, patch("agent.task.runner.wake_runner"):
        approval.decide(card["id"], "approve", note="go ahead")
        job = threads.Thread.call_args.kwargs
        if worker_first:
            job["target"](*job["args"])
        settled = store.complete_round(tid, "Waiting for approval")
        if not worker_first:
            job["target"](*job["args"])

    assert settled["status"] == st.QUEUED
    assert [row["id"] for row in store.claim_next(1)] == [tid]
    message, display = store.take_pending_input(tid)
    assert message.count("go ahead") == display.count("go ahead") == 1


def test_decision_waits_for_other_cards_and_keeps_both_answers(store):
    from agent.task.approval import decide

    task = store.create_task("t", "p")
    tid = task["id"]
    store.claim_next(1)
    first, last = [store.create_approval(tid, label, session_id=task["session_id"])
                   for label in ("Review?", "Merge?")]
    with patch("agent.task.runner.wake_runner") as wake:
        decide(first["id"], "approve", background=False)
        assert store.complete_round(tid, "waiting")["status"] == st.WAITING
        assert store.claim_next(1) == []
        wake.assert_not_called()
        decide(last["id"], "reject", note="revise", background=False)
        wake.assert_called_once()
    resumed, = store.claim_next(1)
    assert "Review?" in resumed["pending_input"] and "revise" in resumed["pending_input"]


def test_late_approval_worker_cannot_restart_a_cancelled_task(store):
    from agent.task import approval, runner

    task = store.create_task("t", "p")
    tid = task["id"]
    store.claim_next(1)
    card = store.create_approval(tid, "Merge?", session_id=task["session_id"])
    with patch.object(approval, "threading") as threads, patch.object(runner, "wake_runner") as wake:
        approval.decide(card["id"], "approve")
        job = threads.Thread.call_args.kwargs
        store.complete_round(tid, "waiting")
        assert runner.cancel_task(tid)
        job["target"](*job["args"])
        wake.assert_not_called()
    assert store.get_task(tid)["status"] == st.CANCELLED
    assert store.claim_next(1) == []


def test_reject_requeues_waiting_task_with_feedback(store):
    from agent.task.approval import DecisionError, decide

    task = store.create_task("t", "p")
    store.claim_next(1)
    store.update_task(task["id"], status=st.WAITING)
    appr = store.create_approval(task["id"], "Merge?", session_id=task["session_id"])
    with patch("agent.task.runner.wake_runner") as wake:
        outcome = decide(appr["id"], "reject", note="not yet", background=False)
    assert outcome["approval"]["status"] == st.REJECTED
    assert wake.call_count == 1
    task = store.get_task(task["id"])
    assert task["status"] == st.QUEUED and "not yet" in task["pending_input"]
    with pytest.raises(DecisionError):
        decide(appr["id"], "approve")


def test_approve_requeues_with_the_note(store):
    from agent.task.approval import decide

    task = store.create_task("t", "p")
    store.update_task(task["id"], status=st.WAITING)
    appr = store.create_approval(task["id"], "Merge?", session_id=task["session_id"])
    with patch("agent.task.runner.wake_runner"):
        decide(appr["id"], "approve", note="squash them", background=False)
    task = store.get_task(task["id"])
    assert task["status"] == st.QUEUED
    assert "squash them" in task["pending_input"] and "squash them" in task["pending_display"]


def test_picking_an_option_tells_the_task_which(store):
    from agent.task.approval import DecisionError, decide

    task = store.create_task("t", "p")
    store.update_task(task["id"], status=st.WAITING)
    appr = store.create_approval(task["id"], "PR #7?", session_id=task["session_id"],
                                 options=["Merge", "Comment"], note_hint="Wording?")
    assert appr["options"] == ["Merge", "Comment"] and appr["note_hint"] == "Wording?"
    with pytest.raises(DecisionError):
        decide(appr["id"], "approve", choice=2, background=False)
    with patch("agent.task.runner.wake_runner"):
        outcome = decide(appr["id"], "approve", note="be kind", choice=1, background=False)
    assert outcome["approval"]["choice"] == "Comment"
    task = store.get_task(task["id"])
    assert "Comment" in task["pending_input"] and "be kind" in task["pending_input"]
    assert "Comment" in task["pending_display"]


def test_plain_approve_picks_the_first_option_and_reject_picks_none(store):
    from agent.task.approval import decide

    first = store.create_approval(0, "A?", session_id="s", options=["Merge", "Comment"])
    second = store.create_approval(0, "B?", session_id="s", options=["Merge", "Comment"])
    with patch("agent.task.approval._resume"):
        assert decide(first["id"], "approve", background=False)["approval"]["choice"] == "Merge"
        assert decide(second["id"], "reject", background=False)["approval"]["choice"] == ""


def test_chat_reply_picks_an_option_and_the_card_lists_them(store):
    from agent.task.commands import try_handle
    from agent.task.notify import approval_card

    appr = store.create_approval(0, "PR #7?", session_id="s", options=["Merge", "Comment"],
                                 origin={"channel_type": "feishu", "receiver": "u1"})
    text = approval_card(appr)
    assert "1. Merge" in text and "2. Comment" in text
    with patch("config.conf", return_value=_conf()), patch("agent.task.approval._resume"):
        reply = try_handle("通过 %d 选 2" % appr["id"], "feishu", "u1")
    assert "Comment" in reply
    assert store.get_approval(appr["id"])["choice"] == "Comment"


def test_chat_cards_point_local_screenshots_to_the_console():
    from agent.task.notify import chat_details

    text = "## Merge\n![PR 390x844](/Users/u/shots/a.png) ![](https://x.io/b.png)"
    out = chat_details(text)
    assert "/Users/u/shots" not in out and "PR 390x844" in out
    assert "https://x.io/b.png" in out


def test_changing_the_target_moves_open_approvals(store):
    from agent.task import runner

    task = store.create_task("t", "p", origin={"agent_id": "a1", "permission_mode": "full"})
    appr = store.create_approval(task["id"], "Merge?", session_id=task["session_id"])
    target = {"channel_type": "feishu", "receiver": "oc_1", "is_group": True,
              "session_id": "oc_1", "instance_id": "feishu", "name": "Dev"}
    with patch("agent.task.notify.notify_approval_pending") as notify:
        changed = runner.configure_task(task["id"], target=target, checkpoints=["a", " a ", ""],
                                         background=False)
    assert changed["origin"]["receiver"] == "oc_1" and changed["origin"]["permission_mode"] == "full"
    assert changed["checkpoints"] == ["a"]
    assert store.get_approval(appr["id"])["origin"]["receiver"] == "oc_1"
    notify.assert_called_once()
    back = runner.configure_task(task["id"], target=None)
    assert "receiver" not in back["origin"] and back["origin"]["agent_id"] == "a1"


# --- tool and api ------------------------------------------------------------------

def test_task_tool_needs_no_switch():
    from agent.tools.task.task import TaskTool

    with patch("config.conf", return_value={}):
        assert TaskTool().is_available()


# --- scheduled runs ----------------------------------------------------------------

_SCHEDULE = {"id": "job1", "name": "daily", "action": {
    "type": "agent_task", "channel_type": "feishu", "receiver": "u1", "task_description": "report"}}


def test_scheduled_runs_skip_the_concurrency_limit(store):
    from agent.task.runner import TaskRunner

    for i in range(3):
        store.create_task(f"m{i}", "p")
    store.create_task("s", "p", source=st.SOURCE_SCHEDULE, schedule_id="job1")
    runner = TaskRunner()
    launched = []
    runner._launch = lambda task: launched.append(task["source"])
    runner._stop.is_set = iter([False, True]).__next__
    with patch("config.conf", return_value={"task": {"enabled": True, "max_concurrency": 1}}), \
            patch.object(runner._wake, "wait"):
        runner._active = {99: "busy"}
        runner._loop()
    assert launched == [st.SOURCE_SCHEDULE]


def test_a_run_cut_off_by_the_step_limit_fails_unless_it_is_waiting(store):
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    def reply(prompt, context=None, on_event=None):
        context["step_limit_reached"] = 100
        return Reply(ReplyType.TEXT, "half done")

    cut = store.create_task("cut", "p")
    asked = store.create_task("asked", "p")
    store.claim_next(2)
    store.create_approval(asked["id"], "Merge?", session_id=asked["session_id"])
    with patch("agent.task.origin.serving_web_channel", return_value=None), \
            patch.object(runner, "_bridge_ref", SimpleNamespace(agent_reply=reply)), \
            patch("agent.task.notify.notify_task_failed") as notified:
        for task in (cut, asked):
            runner.TaskRunner()._run(store.get_task(task["id"]), "", "tok")
    cut, asked = store.get_task(cut["id"]), store.get_task(asked["id"])
    assert cut["status"] == st.FAILED and "100" in cut["error"]
    # The reason stays short; where it stopped is the run's reply, kept as the result.
    assert "half done" not in cut["error"] and cut["result"] == "half done"
    assert cut["error_kind"] == st.ERROR_STEP_LIMIT
    assert notified.call_count == 1
    assert asked["status"] == st.WAITING


def test_a_firing_is_skipped_while_the_last_one_is_active(store):
    from agent.task import runner

    with patch("config.conf", return_value=_conf(enabled=True)), \
            patch("agent.task.runner.wake_runner"):
        assert runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
        assert runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
        assert store.count_tasks(schedule_id="job1") == 1
        first = store.list_tasks(limit=1)[0]
        store.update_task(first["id"], status=st.DONE)
        assert runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
    assert store.count_tasks(schedule_id="job1") == 2


def test_each_firing_runs_in_a_session_of_its_own(store):
    from agent.task import runner

    with patch("config.conf", return_value=_conf(enabled=True)), \
            patch("agent.task.runner.wake_runner"):
        runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
        first = store.list_tasks(limit=1)[0]
        store.update_task(first["id"], status=st.DONE)
        runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
    sessions = [t["session_id"] for t in store.list_tasks(limit=10)]
    assert sorted(sessions) == sorted(st.task_session_id(t["id"]) for t in store.list_tasks(limit=10))
    assert len(set(sessions)) == 2


def test_schedule_edit_after_handoff_only_retargets_the_next_run(store, tmp_path):
    from agent.memory.conversation_store import ConversationStore
    from agent.task import runner
    from agent.tools.scheduler import integration
    from agent.tools.scheduler.task_store import TaskStore

    schedules = TaskStore(str(tmp_path / "schedules.json"))
    history = ConversationStore(tmp_path / "history.db", "a1")
    first = dict(_SCHEDULE["action"], instance_id="bot", notify_session_id="chat-1")
    second = dict(first, receiver="u2", notify_session_id="chat-2")
    schedules.add_task(dict(_SCHEDULE, action=first))

    with patch.object(runner, "wake_runner"), \
            patch.object(integration, "get_task_store", return_value=schedules), \
            patch.object(integration, "_resolve_delivery_channel") as resolve, \
            patch("agent.memory.get_conversation_store", return_value=history), \
            patch.object(runner, "_get_bridge") as bridge:
        for index, action in enumerate((first, second)):
            assert runner.handoff_scheduled_task(schedules.get_task("job1"), "a1")
            task, = store.claim_next(1, scheduled=True)
            if index == 0:
                schedules.update_task("job1", {"action": second})
            result = f"report {index}"
            finished = store.complete_round(task["id"], result)
            runner._deliver_scheduled(finished, result)

            sent = resolve.return_value.send.call_args.args[1]
            assert sent["receiver"] == action["receiver"]
            assert sent["session_id"] == action["notify_session_id"]
            remembered = bridge.return_value.remember_scheduled_output.call_args
            run, = [row for row in history.list_runs(task_id="job1")
                    if row["extras"]["background_task_id"] == task["id"]]
            assert (run["session_id"], remembered.args[0]) == (sent["session_id"], sent["session_id"])
            assert run["extras"]["instance_id"] == "bot"
            assert remembered.args[1] == result
            assert remembered.kwargs["run_id"] == run["run_id"]


def test_scheduled_board_prompt_explains_the_silence_marker():
    from agent.task.runner import _build_prompt
    from common.const import SILENT_REPLY_MARKER

    prompt = _build_prompt({"source": st.SOURCE_SCHEDULE, "prompt": "Notify me only if the price drops"})
    assert SILENT_REPLY_MARKER in prompt


@pytest.mark.parametrize("content,should_send", [
    ("[NO_REPLY]", False),
    ('"\u200b[no_reply]"', False),
    ("```text\n[NO_REPLY]\n```", False),
    ("Price dropped to 42", True),
    ("The alert mentions [NO_REPLY]", True),
])
def test_scheduled_text_delivery_after_handoff(store, tmp_path, content, should_send):
    from agent.memory.conversation_store import ConversationStore
    from agent.task import runner
    from agent.tools.scheduler import integration
    from bridge.reply import Reply, ReplyType

    with patch.object(runner, "wake_runner"):
        assert runner.handoff_scheduled_task(_SCHEDULE, "a1")
    task, = store.claim_next(1, scheduled=True)
    reply = Reply(ReplyType.TEXT, content)
    history = ConversationStore(tmp_path / "history.db", "a1")
    with patch.object(integration, "_resolve_delivery_channel") as resolve, \
            patch.object(runner, "_schedule_of", return_value=_SCHEDULE), \
            patch("agent.memory.get_conversation_store", return_value=history), \
            patch.object(runner, "_run_agent", return_value=reply), \
            patch.object(runner, "_get_bridge"), \
            patch.object(integration, "_remember_delivered_output") as remember:
        runner.TaskRunner()._run(task, "a1", "token")

    finished = store.get_task(task["id"])
    assert finished["status"] == st.DONE
    unread = store.list_unread_results()
    run, = history.list_runs(task_source="scheduler")
    assert run["status"] == "done"
    if should_send:
        assert finished["result"] == content
        assert [t["id"] for t in unread] == [task["id"]]
        resolve.return_value.send.assert_called_once()
        assert resolve.return_value.send.call_args.args[0] is reply
        assert run["extras"]["output_preview"] == content
        remember.assert_called_once()
    else:
        assert finished["result"] == ""
        assert finished["read_at"] == finished["finished_at"]
        assert unread == []
        resolve.return_value.send.assert_not_called()
        assert "output_preview" not in run["extras"]
        remember.assert_not_called()


@pytest.mark.parametrize("source,origin,step_limit", [
    (st.SOURCE_MANUAL, {}, 0),
    (st.SOURCE_SCHEDULE, {"follow_up": True}, 0),
    (st.SOURCE_SCHEDULE, {}, 5),
])
def test_silence_marker_keeps_other_results_unread(store, source, origin, step_limit):
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    store.create_task("report", "check the price", source=source, origin=origin)
    task, = store.claim_next(1)
    with patch.object(runner, "deliver_result"), patch.object(runner.TaskRunner, "_notify_failure"):
        runner.TaskRunner()._finish(task, Reply(ReplyType.TEXT, "[NO_REPLY]"), step_limit=step_limit)

    unread, = store.list_unread_results()
    assert unread["id"] == task["id"]
    if step_limit:
        assert unread["status"] == st.FAILED
        assert unread["error_kind"] == st.ERROR_STEP_LIMIT
    else:
        assert unread["result"] == "[NO_REPLY]"


@pytest.mark.parametrize("reply_type,ref", [
    ("IMAGE", "/tmp/chart.png"), ("FILE", "file:///tmp/report.csv"), ("FILE", "[NO_REPLY]"),
])
def test_scheduled_result_is_delivered_as_the_original_reply(store, reply_type, ref):
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    task = store.create_task("daily", "report", source=st.SOURCE_SCHEDULE, schedule_id="job1",
                             origin={"channel_type": "feishu", "receiver": "u1", "session_id": "u1"})
    store.claim_next(1)
    attachment = Reply(ReplyType[reply_type], ref)
    with patch("agent.task.origin.send_to_origin", return_value=True) as send, \
            patch("agent.task.origin.send_text_to_origin") as send_text, \
            patch.object(runner, "_record_schedule_run", return_value="r1") as record, \
            patch.object(runner, "_schedule_of", return_value=_SCHEDULE), \
            patch.object(runner, "_get_bridge"), \
            patch("agent.tools.scheduler.integration._remember_delivered_output") as remember:
        runner.TaskRunner()._finish(task, attachment)
    assert send.call_args.args[1] is attachment
    assert [t["id"] for t in store.list_unread_results()] == [task["id"]]
    send_text.assert_not_called()
    assert record.call_args.kwargs["status"] == "done"
    assert remember.call_args.args[3] == ref


def _call(handler, method, body=None, params=None):
    import json

    from channel.web.api import tasks as api

    with patch.object(api, "_require_auth"), \
            patch.object(api.web, "header"), \
            patch.object(api.web, "data", return_value=json.dumps(body or {}).encode()), \
            patch.object(api.web, "input", side_effect=lambda **d: SimpleNamespace(**{**d, **(params or {})})):
        return json.loads(getattr(handler(), method)())


def test_api_creates_and_reports_tasks(store):
    from channel.web.api import tasks as api

    with patch("config.conf", return_value=_conf(enabled=True)), \
            patch("agent.task.runner.wake_runner"), \
            patch.object(api, "_default_agent_id", return_value="a1"):
        created = _call(api.TasksHandler, "POST", {"prompt": "write the weekly report\nmore"})
        assert created["status"] == "success"
        assert created["task"]["title"] == "write the weekly report"
        board = _call(api.TasksHandler, "GET", params={"agent_id": ""})
        assert [t["id"] for t in board["tasks"]] == [created["task"]["id"]]
        assert "pending_input" not in board["tasks"][0]

        store.create_approval(0, "Push", session_id="s")
        summary = _call(api.TaskSummaryHandler, "GET", params={"since": "1"})
        assert summary["pending_approvals"] == 1
        assert [e["type"] for e in summary["events"]] == ["approval"]


def test_list_filters_by_status_and_source_and_pages(store):
    ids = []
    for i, source in enumerate((st.SOURCE_MANUAL, st.SOURCE_SCHEDULE, st.SOURCE_SCHEDULE, st.SOURCE_CHAT)):
        task = store.create_task(f"t{i}", "p", source=source)
        store.update_task(task["id"], status=st.DONE if i < 3 else st.FAILED)
        ids.append(task["id"])

    assert store.count_tasks(statuses=[st.DONE]) == 3
    assert store.count_tasks(statuses=[st.DONE], source=st.SOURCE_SCHEDULE) == 2
    first = store.list_tasks(statuses=[st.DONE], limit=2)
    rest = store.list_tasks(statuses=[st.DONE], limit=2, offset=2)
    assert [t["id"] for t in first + rest] == sorted(ids[:3], reverse=True)

    from channel.web.api import tasks as api

    with patch("config.conf", return_value=_conf(enabled=True)), \
            patch.object(api, "_default_agent_id", return_value="a1"):
        page = _call(api.TasksHandler, "GET", params={"agent_id": "", "status": "failed,cancelled", "source": ""})
    assert [t["id"] for t in page["tasks"]] == [ids[3]]
    assert page["total"] == 1
    assert page["counts"][st.DONE] == 3


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    import agent.evolution.trigger as evolution
    from agent.memory import clear_conversation_store_cache
    from agent.registry import AgentProfile, AgentRegistry, set_agent_registry
    from agent.tools.scheduler import integration
    from bridge.agent_bridge import AgentBridge
    from config import conf

    set_agent_registry(AgentRegistry([AgentProfile("default", "Default", str(tmp_path / "ws"))], "default"))
    clear_conversation_store_cache()
    monkeypatch.setitem(conf(), "conversation_persistence", True)
    monkeypatch.setattr(integration, "init_scheduler", lambda *args: False)
    monkeypatch.setattr(evolution, "start_evolution_trigger", lambda *args: None)
    try:
        yield AgentBridge(object())
    finally:
        clear_conversation_store_cache()
        set_agent_registry(None)


def _texts(messages):
    return [b.get("text", "") for m in messages for b in (m.get("content") or []) if isinstance(b, dict)]


def test_chat_keeps_only_the_latest_task_results(bridge):
    bridge.get_conversation_store().append_messages(
        "chat",
        [{"role": "user", "content": [{"type": "text", "text": "start tasks"}]}],
        channel_type="web",
    )
    for task_id in range(1, 8):
        bridge.remember_task_output("chat", task_id, f"t{task_id}", f"result {task_id}", channel_type="web")
    kept = [t for t in _texts(bridge.get_conversation_store().load_messages("chat")) if t.startswith("[TASK]")]
    assert kept == [f"[TASK] #{n} t{n}" for n in range(3, 8)]


def test_finished_task_does_not_resurrect_deleted_session(bridge, store):
    from agent.task import runner

    conv_store = bridge.get_conversation_store()
    conv_store.append_messages(
        "chat_deleted",
        [{"role": "user", "content": [{"type": "text", "text": "run report in background"}]}],
        channel_type="web",
    )
    assert [s["session_id"] for s in conv_store.list_sessions()["sessions"]] == ["chat_deleted"]

    task = store.create_task(
        "Report",
        "Generate report",
        origin={"channel_type": "web", "session_id": "chat_deleted", "receiver": "chat_deleted"},
    )
    store.update_task(task["id"], status=st.DONE, result="Final report body")

    # User deletes the conversation before the background task finishes.
    conv_store.clear_session("chat_deleted")
    assert conv_store.list_sessions()["sessions"] == []

    with patch.object(runner, "_bridge_ref", bridge), patch("agent.task.origin.send_text_to_origin"):
        runner.deliver_result(store.get_task(task["id"]))

    # The deleted conversation stays deleted; the task board still keeps the result.
    assert conv_store.list_sessions()["sessions"] == []
    assert conv_store.load_messages("chat_deleted") == []
    assert store.get_task(task["id"])["result"] == "Final report body"


def test_finished_task_still_remembers_in_live_session(bridge, store):
    from agent.task import runner

    conv_store = bridge.get_conversation_store()
    conv_store.append_messages(
        "chat_live",
        [{"role": "user", "content": [{"type": "text", "text": "run report in background"}]}],
        channel_type="web",
    )

    task = store.create_task(
        "Report",
        "Generate report",
        origin={"channel_type": "web", "session_id": "chat_live", "receiver": "chat_live"},
    )
    store.update_task(task["id"], status=st.DONE, result="Final report body")

    with patch.object(runner, "_bridge_ref", bridge), patch("agent.task.origin.send_text_to_origin"):
        runner.deliver_result(store.get_task(task["id"]))

    sessions = {s["session_id"]: s["title"] for s in conv_store.list_sessions()["sessions"]}
    assert sessions == {"chat_live": "run report in background"}
    texts = _texts(conv_store.load_messages("chat_live"))
    assert any(t.startswith("[TASK] #") for t in texts)
    assert any("Final report body" in t for t in texts)


def test_reply_depends_on_where_the_task_is(store):
    from agent.protocol.steer import SteerResult, SteerStatus
    from agent.task import runner

    running = store.create_task("r", "p")
    store.update_task(running["id"], status=st.RUNNING, run_count=1)
    queued = store.create_task("q", "p")
    done = store.create_task("d", "p", source=st.SOURCE_SCHEDULE, schedule_id="job1")
    store.update_task(done["id"], status=st.DONE, run_count=1, result="first")
    fake_bridge = SimpleNamespace(steer_session=lambda *a: SteerResult(SteerStatus.ACCEPTED))

    with patch.object(runner, "_bridge_ref", fake_bridge), patch("agent.task.runner.wake_runner"):
        assert runner.reply_to_task(running["id"], "use the new data") == "steer"
        assert runner.reply_to_task(queued["id"], "also the appendix") == "queued"
        assert runner.reply_to_task(done["id"], "add a chart") == "reopened"
        assert runner.reply_to_task(done["id"], "  ") is None

    assert store.get_task(queued["id"])["pending_input"] == "also the appendix"
    reopened = store.get_task(done["id"])
    assert reopened["status"] == st.QUEUED and reopened["origin"]["follow_up"]
    assert reopened["pending_display"] == "add a chart"


def test_reply_while_steering_is_closed_waits_for_the_next_round(store):
    from agent.protocol.steer import SteerResult, SteerStatus
    from agent.task import runner

    task = store.create_task("r", "p")
    store.update_task(task["id"], status=st.RUNNING, run_count=1)
    fake_bridge = SimpleNamespace(steer_session=lambda *a: SteerResult(SteerStatus.INACTIVE))
    with patch.object(runner, "_bridge_ref", fake_bridge):
        assert runner.reply_to_task(task["id"], "one more thing") == "queued"
    assert store.get_task(task["id"])["pending_input"] == "one more thing"


def test_follow_up_of_a_scheduled_run_stays_on_the_board(store):
    from agent.task import runner

    task = store.create_task("daily", "report", source=st.SOURCE_SCHEDULE, schedule_id="job1",
                             origin={"channel_type": "feishu", "receiver": "u1", "follow_up": True})
    store.update_task(task["id"], status=st.DONE, result="again")
    with patch.object(runner, "_deliver_scheduled") as deliver, \
            patch("agent.task.notify.notify_task_done"):
        runner.deliver_result(store.get_task(task["id"]))
    deliver.assert_not_called()


def test_round_display_shows_what_the_user_wrote(store):
    from agent.task.runner import _round_display

    first = {"id": 1, "prompt": "weekly report", "run_count": 1, "pending_display": ""}
    assert _round_display(first, "[Background task #1] ...") == "weekly report"
    later = {"id": 1, "prompt": "weekly report", "run_count": 2, "pending_display": "add a chart"}
    assert _round_display(later, "add a chart") == "add a chart"


def test_a_run_streams_to_the_console_and_always_closes(store):
    from agent.task import runner
    from bridge.reply import Reply, ReplyType

    web = SimpleNamespace(opened=[], closed=[])
    web.open_background_stream = lambda token, sid, aid: web.opened.append((token, sid, aid)) or "cb"
    web.close_background_stream = lambda token, content="": web.closed.append((token, content))
    seen = {}

    def reply(prompt, context=None, on_event=None):
        seen["on_event"] = on_event
        seen["display"] = context["display"]
        return Reply(ReplyType.TEXT, "all done")

    task = store.create_task("t", "weekly report")
    task["run_count"] = 1
    with patch("agent.task.origin.serving_web_channel", return_value=web), \
            patch.object(runner, "_bridge_ref", SimpleNamespace(agent_reply=reply)):
        runner._run_agent(task, "a1", "prompt", "tok")
    assert web.opened == [("tok", task["session_id"], "a1")]
    assert web.closed == [("tok", "all done")]
    assert seen == {"on_event": "cb", "display": "weekly report"}

    def boom(prompt, context=None, on_event=None):
        raise RuntimeError("model down")

    with patch("agent.task.origin.serving_web_channel", return_value=web), \
            patch.object(runner, "_bridge_ref", SimpleNamespace(agent_reply=boom)):
        with pytest.raises(RuntimeError):
            runner._run_agent(task, "a1", "prompt", "tok2")
    assert web.closed[-1] == ("tok2", "")


def test_output_landing_mid_run_survives_the_run():
    import threading

    import agent.protocol.agent as agent_mod
    from agent.protocol.agent import Agent

    landed = [
        {"role": "user", "content": [{"type": "text", "text": "[TASK] #1 report"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "done"}]},
    ]

    class Executor:
        def __init__(self, *, agent, messages, **_):
            self.agent, self.messages = agent, list(messages)

        def run_start_index(self):
            return None

        def run_stream(self, text):
            self.messages.append({"role": "user", "content": [{"type": "text", "text": text}]})
            with self.agent.messages_lock:
                self.agent.messages.extend(landed)
            self.messages.append({"role": "assistant", "content": [{"type": "text", "text": "answer"}]})
            return "answer"

    agent = Agent.__new__(Agent)
    agent.model, agent.tools, agent.max_steps = object(), [], 10
    agent.messages = [{"role": "user", "content": [{"type": "text", "text": "q0"}]},
                      {"role": "assistant", "content": [{"type": "text", "text": "a0"}]}]
    agent.messages_lock = threading.Lock()
    agent.get_full_system_prompt = lambda skill_filter=None: "sys"
    agent._execute_post_process_tools = lambda: None
    with patch.object(agent_mod, "AgentStreamExecutor", Executor):
        agent.run_stream("hi")

    assert _texts(agent.messages) == ["q0", "a0", "hi", "answer", "[TASK] #1 report", "done"]
    assert _texts(agent._last_run_new_messages) == ["hi", "answer"]


def test_task_code_never_creates_the_web_channel():
    from common.singleton import singleton
    from agent.task.origin import serving_web_channel

    made = []

    @singleton
    class Thing:
        def __init__(self):
            made.append(1)

    assert Thing.peek() is None and not made
    assert Thing.peek() is None
    assert Thing() is Thing.peek()
    assert made == [1]

    with patch("channel.web.core.channel.WebChannel") as web_cls:
        web_cls.peek.return_value = None
        assert serving_web_channel() is None
        web_cls.assert_not_called()
