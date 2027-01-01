# encoding:utf-8
"""Stopping tasks: a stopped run, a stopped reply and what comes after."""

import json
import sqlite3
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor
from agent.protocol.cancel import AgentCancelledError
from agent.task import overview
from agent.task import runner
from agent.task import store as st
from bridge.reply import Reply, ReplyType

_SCHEDULE = {"id": "job1", "name": "daily", "action": {
    "type": "agent_task", "channel_type": "feishu", "receiver": "u1", "task_description": "report"}}


@pytest.fixture(autouse=True)
def _zh():
    with patch("common.i18n.get_language", return_value="zh"):
        yield


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


def _running(store, **fields):
    task = store.create_task("t", "do it")
    store.claim_next(1)
    if fields:
        store.update_task(task["id"], **fields)
    return store.get_task(task["id"])


def _reply(text="partial", cancelled=False):
    reply = Reply(ReplyType.TEXT, text)
    reply.cancelled = cancelled
    return reply


# --- a reply the user stopped ---------------------------------------------------

def test_a_stopped_reply_waits_for_the_user_and_is_not_delivered(store):
    task = _running(store)
    with patch("agent.task.runner.deliver_result") as deliver:
        runner.TaskRunner()._finish(task, _reply(cancelled=True))
    deliver.assert_not_called()
    after = store.get_task(task["id"])
    assert after["status"] == st.WAITING and after["result"] == "partial"
    assert overview.status_line(after) == "回复已中断，等用户继续"


def test_a_follow_up_the_stopped_run_never_read_carries_it_on(store):
    task = _running(store)
    store.append_pending_input(task["id"], "do this instead")
    with patch("agent.task.runner.deliver_result") as deliver:
        runner.TaskRunner()._finish(task, _reply(cancelled=True))
    deliver.assert_not_called()
    assert store.get_task(task["id"])["status"] == st.QUEUED


def test_a_message_sent_after_stopping_the_reply_waits_for_the_next_round(store):
    from agent.protocol import get_cancel_registry

    task = _running(store)
    active = runner.TaskRunner()
    active._active[task["id"]] = "task_stop_test"
    get_cancel_registry().register("task_stop_test").set()
    bridge = MagicMock()
    try:
        with patch("agent.task.runner.get_runner", return_value=active), \
                patch("agent.task.runner._get_bridge", return_value=bridge):
            assert runner.reply_to_task(task["id"], "do this instead") == "queued"
    finally:
        get_cancel_registry().unregister("task_stop_test")
    # The stopping round would drop it; the next one reads it.
    bridge.steer_session.assert_not_called()
    with patch("agent.task.runner.deliver_result") as deliver:
        active._finish(task, _reply(cancelled=True))
    deliver.assert_not_called()
    after = store.get_task(task["id"])
    assert after["status"] == st.QUEUED and after["pending_input"] == "do this instead"


def test_a_finished_reply_is_still_delivered(store):
    task = _running(store)
    with patch("agent.task.runner.deliver_result") as deliver:
        runner.TaskRunner()._finish(task, _reply("all done"))
    deliver.assert_called_once()
    assert store.get_task(task["id"])["status"] == st.DONE


def test_a_message_carries_a_stopped_reply_on(store):
    task = _running(store, status=st.WAITING)
    with patch("agent.task.runner.wake_runner") as wake:
        assert runner.reply_to_task(task["id"], "go on") == "reopened"
    wake.assert_called_once()
    after = store.get_task(task["id"])
    assert after["status"] == st.QUEUED and after["pending_input"] == "go on"


def test_a_message_does_not_skip_an_open_approval(store):
    task = _running(store, status=st.WAITING)
    store.create_approval(task["id"], "Send the email?", session_id=task["session_id"])
    with patch("agent.task.runner.wake_runner") as wake:
        assert runner.reply_to_task(task["id"], "and cc me") == "queued"
    wake.assert_not_called()
    after = store.get_task(task["id"])
    assert after["status"] == st.WAITING and after["pending_input"] == "and cc me"
    assert overview.status_line(after) == "等用户审批"


def test_the_board_tells_a_stopped_reply_from_an_open_approval(store):
    stopped = _running(store, status=st.WAITING)
    asking = _running(store, status=st.WAITING)
    store.create_approval(asking["id"], "Send it?", session_id=asking["session_id"])
    assert store.tasks_awaiting_approval([stopped["id"], asking["id"]]) == {asking["id"]}
    assert store.tasks_awaiting_approval([]) == set()


def _api_get(handler, params=None, args=()):
    from channel.web.api import tasks as api

    with patch.object(api, "_require_auth"), patch.object(api.web, "header"), \
            patch.object(api.web, "input", side_effect=lambda **d: SimpleNamespace(**{**d, **(params or {})})), \
            patch.object(api, "_default_agent_id", return_value="a1"):
        return json.loads(handler().GET(*args))


def test_the_api_says_which_waiting_tasks_ask_for_an_approval(store):
    from channel.web.api import tasks as api

    stopped = _running(store, status=st.WAITING)
    asking = _running(store, status=st.WAITING)
    store.create_approval(asking["id"], "Send it?", session_id=asking["session_id"])
    running = _running(store)
    cards = {t["id"]: t for t in _api_get(api.TasksHandler)["tasks"]}
    assert cards[stopped["id"]]["awaiting_approval"] is False
    assert cards[asking["id"]]["awaiting_approval"] is True
    assert "awaiting_approval" not in cards[running["id"]]
    assert _api_get(api.TaskDetailHandler, args=(str(stopped["id"]),))["task"]["awaiting_approval"] is False


def test_the_task_list_tells_a_stopped_reply_from_an_open_approval(store):
    stopped = _running(store, status=st.WAITING)
    asking = _running(store, status=st.WAITING)
    store.create_approval(asking["id"], "Send it?", session_id=asking["session_id"])
    lines = overview.task_lines([store.get_task(stopped["id"]), store.get_task(asking["id"])])
    assert lines[0].endswith("回复已中断，等用户继续") and lines[1].endswith("等用户审批")


# --- stopping a task ----------------------------------------------------------

@pytest.mark.parametrize("stop_before_launch", [True, False], ids=["claimed", "dispatched"])
def test_stopped_task_never_starts_agent_work(store, stop_before_launch):
    from bridge.agent_bridge import AgentBridge

    task = _running(store)
    active = runner.TaskRunner()
    bridge = SimpleNamespace(agent_registry=SimpleNamespace(default_agent_id="main"),
                             _cancel_key=AgentBridge._cancel_key)
    with patch.object(runner, "get_runner", return_value=active), \
            patch.object(runner, "_get_bridge", return_value=bridge), \
            patch.object(runner, "_run_agent", return_value=_reply()) as run_agent, \
            patch.object(threading.Thread, "start", autospec=True) as start:
        if stop_before_launch:
            assert runner.cancel_task(task["id"])
        active._launch(task)
        if not stop_before_launch:
            assert runner.cancel_task(task["id"])
            assert store.get_task(task["id"])["status"] == st.STOPPING
        start.call_args.args[0].run()

    run_agent.assert_not_called()
    assert store.get_task(task["id"])["status"] == st.CANCELLED
    assert not active.is_active(task["id"])


def test_stop_during_agent_setup_reaches_the_bridge_cancel_event(store, monkeypatch):
    from agent.protocol.cancel import CancelTokenRegistry
    from bridge.agent_bridge import AgentBridge

    task = _running(store, agent_id="research")
    active = runner.TaskRunner()
    registry = CancelTokenRegistry()
    monkeypatch.setattr("agent.protocol.cancel._registry", registry)
    session_key = AgentBridge._cancel_key("research", task["session_id"], "main")
    observed = []

    def agent_reply(prompt, context, on_event):
        key = AgentBridge._cancel_key("research", context["request_id"], "main")
        stopped = runner.cancel_task(task["id"])
        # The bridge registers the request after preparing the turn.
        event = registry.register(key, session_id=session_key)
        observed.append((key, stopped, event.is_set(), registry.has_active(session_key)))
        return _reply(cancelled=event.is_set())

    bridge = SimpleNamespace(agent_registry=SimpleNamespace(default_agent_id="main"),
                             _cancel_key=AgentBridge._cancel_key, agent_reply=agent_reply)
    with patch.object(runner, "get_runner", return_value=active), \
            patch.object(runner, "_get_bridge", return_value=bridge), \
            patch("agent.task.origin.serving_web_channel", return_value=None), \
            patch.object(threading.Thread, "start", threading.Thread.run):
        active._launch(task)
    (key, stopped, signalled, session_registered), = observed
    assert stopped and signalled and session_registered
    assert store.get_task(task["id"])["status"] == st.CANCELLED
    assert registry.get_event(key) is None and not registry.has_active(session_key)


@pytest.mark.parametrize("source", [st.SOURCE_MANUAL, st.SOURCE_SCHEDULE])
def test_follow_up_keeps_its_cancel_event_after_previous_delivery(store, source):
    from agent.protocol import get_cancel_registry
    from bridge.agent_bridge import AgentBridge

    task = store.create_task("t", "do it", source=source)
    active = runner.TaskRunner()
    bridge = SimpleNamespace(agent_registry=SimpleNamespace(default_agent_id="main"),
                             _cancel_key=AgentBridge._cancel_key)
    observed = []

    def dispatch():
        with patch.object(active._stop, "is_set", side_effect=[False, True]), \
                patch.object(active._wake, "wait"):
            active._loop()

    def deliver(*args, **kwargs):
        runner.reply_to_task(task["id"], "go on")
        # Give the dispatcher a turn before the first worker reaches cleanup.
        dispatch()
        observed.append(store.get_task(task["id"])["status"])

    def run_agent(current, agent_id, prompt, token, outcome):
        if current["run_count"] == 1:
            return _reply()
        event = get_cancel_registry().get_event(token)
        runner.cancel_task(task["id"])
        observed.append((prompt, event.is_set(), store.get_task(task["id"])["status"]))
        return _reply(cancelled=True)

    with patch.object(runner, "get_runner", return_value=active), patch.object(runner, "wake_runner"), \
            patch.object(runner, "_get_bridge", return_value=bridge), \
            patch.object(runner, "task_settings", return_value={"max_concurrency": 2}), \
            patch.object(runner, "deliver_result", side_effect=deliver), \
            patch.object(runner, "_run_agent", side_effect=run_agent), \
            patch.object(threading.Thread, "start", autospec=True) as start:
        dispatch()
        # Run each captured worker synchronously so delivery controls the race.
        start.call_args.args[0].run()
        dispatch()
        assert start.call_count == 2
        start.call_args.args[0].run()

    assert observed == [st.QUEUED, ("go on", True, st.STOPPING)]
    assert store.get_task(task["id"])["status"] == st.CANCELLED
    assert not active.is_active(task["id"])


@pytest.mark.parametrize("source", [st.SOURCE_MANUAL, st.SOURCE_SCHEDULE])
@pytest.mark.parametrize("stop", [False, True])
def test_failed_worker_start_does_not_strand_a_claimed_batch(store, source, stop):
    from bridge.agent_bridge import AgentBridge

    first, second = [store.create_task(name, "do it", source=source) for name in ("a", "b")]
    active = runner.TaskRunner()
    bridge = SimpleNamespace(agent_registry=SimpleNamespace(default_agent_id="main"),
                             _cancel_key=AgentBridge._cancel_key)
    launched = []

    def start(thread):
        launched.append(thread.name)
        if len(launched) == 1:
            if stop:
                runner.cancel_task(first["id"])
            raise RuntimeError("cannot start worker")
        thread.run()

    def dispatch():
        with patch.object(active._stop, "is_set", side_effect=[False, True]), \
                patch.object(active._wake, "wait"):
            active._loop()

    with patch.object(runner, "get_runner", return_value=active), \
            patch.object(runner, "_get_bridge", return_value=bridge), \
            patch.object(runner, "task_settings", return_value={"max_concurrency": 2}), \
            patch.object(runner, "deliver_result"), \
            patch.object(runner, "_run_agent", return_value=_reply()), \
            patch.object(threading.Thread, "start", start):
        dispatch()
        assert store.get_task(second["id"])["status"] == st.DONE
        assert not active.is_active(first["id"])
        assert first["id"] not in active._scheduled
        row = store.get_task(first["id"])
        assert row["status"] == (st.CANCELLED if stop else st.QUEUED)
        assert row["run_count"] == 0
        dispatch()
        row = store.get_task(first["id"])
        assert row["status"] == (st.CANCELLED if stop else st.DONE)
        assert row["run_count"] == (0 if stop else 1)


@pytest.mark.parametrize("source", [st.SOURCE_MANUAL, st.SOURCE_SCHEDULE])
@pytest.mark.parametrize("failure", ["update_task", "expire_for_task"])
def test_cleanup_error_releases_the_worker_and_wakes_the_queue(store, source, failure):
    from bridge.agent_bridge import AgentBridge

    store.create_task("first", "do it", source=source)
    first, = store.claim_next(1)
    second = store.create_task("second", "do it")
    active = runner.TaskRunner()
    bridge = SimpleNamespace(agent_registry=SimpleNamespace(default_agent_id="main"),
                             _cancel_key=AgentBridge._cancel_key)
    with patch.object(runner, "_get_bridge", return_value=bridge), \
            patch.object(runner, "task_settings", return_value={"max_concurrency": 1}), \
            patch.object(runner, "deliver_result"), \
            patch.object(runner, "_run_agent", return_value=_reply()), \
            patch.object(threading.Thread, "start", autospec=True) as start:
        active._launch(first)
        if failure == "expire_for_task":
            store.update_task(first["id"], status=st.STOPPING)
        # Run after _launch returns so its startup recovery cannot mask a leaked slot.
        with patch.object(store, failure, side_effect=sqlite3.OperationalError("database is locked")) as failed:
            start.call_args.args[0].run()
        failed.assert_called_once()
        assert store.get_task(first["id"])["status"] == (st.DONE if failure == "update_task" else st.CANCELLED)
        assert not active.is_active(first["id"])
        assert first["id"] not in active._scheduled
        assert active._wake.is_set()

        with patch.object(active._stop, "is_set", side_effect=[False, True]), \
                patch.object(active._wake, "wait"):
            active._loop()
        assert start.call_count == 2
        start.call_args.args[0].run()
        assert store.get_task(second["id"])["status"] == st.DONE


def test_releasing_an_old_claim_does_not_requeue_a_new_round(store):
    task = _running(store)
    store.append_pending_input(task["id"], "one more thing")
    store.complete_round(task["id"], result="done")
    current, = store.claim_next(1)
    store.release_unstarted(task)
    assert store.get_task(task["id"]) == current


def test_a_run_in_flight_is_stopping_until_it_ends(store):
    task = _running(store)
    active = MagicMock()
    active.is_active.return_value = True
    with patch("agent.task.runner.get_runner", return_value=active):
        assert runner.cancel_task(task["id"])
        assert store.get_task(task["id"])["status"] == st.STOPPING
        assert runner.cancel_task(task["id"])  # asking again is not an error
    active.cancel.assert_called_once_with(task["id"])
    assert overview.status_line(store.get_task(task["id"])) == "正在停止"
    assert runner.reply_to_task(task["id"], "wait") is None

    # The run winds down as cancelled, and is not delivered or failed.
    with patch("agent.task.runner._run_agent", return_value=_reply(cancelled=True)), \
            patch("agent.task.runner.deliver_result") as deliver:
        runner.TaskRunner()._run(store.get_task(task["id"]), "a1", "tok")
    deliver.assert_not_called()
    after = store.get_task(task["id"])
    assert after["status"] == st.CANCELLED and after["finished_at"]


def test_a_run_that_crashes_while_stopping_still_ends_cancelled(store):
    task = _running(store)

    def stop_then_fail(*args):
        store.update_task(task["id"], status=st.STOPPING)
        raise RuntimeError("boom")

    with patch("agent.task.runner._run_agent", side_effect=stop_then_fail):
        runner.TaskRunner()._run(task, "a1", "tok")
    assert store.get_task(task["id"])["status"] == st.CANCELLED


def test_approvals_raised_while_stopping_expire_with_the_task(store):
    task = _running(store, status=st.STOPPING)
    store.create_approval(task["id"], "Post it?", session_id=task["session_id"])
    with patch("agent.task.runner._run_agent", return_value=_reply(cancelled=True)):
        runner.TaskRunner()._run(store.get_task(task["id"]), "a1", "tok")
    assert store.get_task(task["id"])["status"] == st.CANCELLED
    assert not store.pending_for_task(task["id"])


def test_a_task_with_nothing_running_here_is_cancelled_at_once(store):
    task = _running(store, status=st.WAITING)
    idle = MagicMock()
    idle.is_active.return_value = False
    with patch("agent.task.runner.get_runner", return_value=idle):
        assert runner.cancel_task(task["id"])
    assert store.get_task(task["id"])["status"] == st.CANCELLED


def test_a_restart_ends_tasks_left_stopping(store):
    stopping = _running(store, status=st.STOPPING)
    pending, answered = [store.create_approval(stopping["id"], label, session_id=stopping["session_id"])
                         for label in ("Post?", "Edit?")]
    assert store.decide_approval(answered["id"], st.APPROVED)
    other = store.create_approval(0, "Review?", session_id="other")
    running = store.create_task("r", "p")
    store.claim_next(1)
    assert store.requeue_interrupted() == 1
    assert store.get_task(running["id"])["status"] == st.QUEUED
    after = store.get_task(stopping["id"])
    assert after["status"] == st.CANCELLED and after["finished_at"]
    expired = store.get_approval(pending["id"])
    assert expired["status"] == st.EXPIRED and expired["decided_at"]
    assert not store.decide_approval(pending["id"], st.APPROVED)
    assert store.get_approval(answered["id"])["status"] == st.APPROVED
    assert store.get_approval(other["id"])["status"] == st.PENDING


# --- schedules ------------------------------------------------------------------

@pytest.fixture
def scheduled(store):
    with patch("agent.task.runner.wake_runner"):
        yield store


def _fire(store):
    assert runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
    return store.list_tasks(schedule_id="job1")


def test_a_stopped_firing_stays_open_and_lets_the_next_one_through(scheduled):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=st.WAITING)
    tasks = _fire(scheduled)
    assert len(tasks) == 2 and len({t["session_id"] for t in tasks}) == 2
    assert scheduled.get_task(first["id"])["status"] == st.WAITING


def test_a_firing_waiting_for_approval_holds_the_schedule(scheduled):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=st.WAITING)
    scheduled.create_approval(first["id"], "Post it?", session_id=first["session_id"])
    assert len(_fire(scheduled)) == 1


@pytest.mark.parametrize("status", [st.QUEUED, st.RUNNING, st.STOPPING])
def test_a_firing_still_going_holds_the_schedule(scheduled, status):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=status)
    assert len(_fire(scheduled)) == 1


def test_a_competing_handoff_cannot_queue_the_same_schedule_twice(scheduled, monkeypatch):
    other = st.TaskStore(scheduled.db_path)
    create = scheduled.create_task

    def create_after_other_firing(**kwargs):
        # A second dispatcher commits just before this one starts its insert.
        with patch.object(st, "_store", other):
            assert runner.handoff_scheduled_task(_SCHEDULE, "a1", "manual")
        return create(**kwargs)

    monkeypatch.setattr(scheduled, "create_task", create_after_other_firing)
    with patch.object(runner, "wake_runner") as wake:
        tasks = _fire(scheduled)
    assert [task["origin"]["trigger"] for task in tasks] == ["manual"]
    wake.assert_called_once_with()


def test_a_pending_approval_holds_the_schedule_even_behind_stopped_replies(scheduled):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=st.WAITING)
    scheduled.create_approval(first["id"], "Post it?", session_id=first["session_id"])
    # Fill a page of more recent stopped replies in one transaction.
    conn = scheduled._connect()
    try:
        conn.executemany(
            "INSERT INTO tasks (schedule_id, source, status, updated_at) VALUES (?, ?, ?, ?)",
            [("job1", st.SOURCE_SCHEDULE, st.WAITING, time.time())] * 1000,
        )
        conn.commit()
    finally:
        conn.close()
    assert runner.handoff_scheduled_task(_SCHEDULE, "a1")
    assert scheduled.count_tasks(schedule_id="job1", statuses=[st.QUEUED]) == 0


def test_many_stopped_firings_do_not_hide_one_still_running(scheduled):
    first = _fire(scheduled)[0]
    scheduled.update_task(first["id"], status=st.RUNNING)
    for _ in range(60):
        stopped = scheduled.create_task("old", "p", source=st.SOURCE_SCHEDULE, schedule_id="job1")
        scheduled.update_task(stopped["id"], status=st.WAITING)
    runner.handoff_scheduled_task(_SCHEDULE, "a1", "scheduled")
    assert scheduled.count_tasks(schedule_id="job1") == 61


# --- the model call ---------------------------------------------------------------

def _executor(monkeypatch, call_stream, cancel_event):
    executor = AgentStreamExecutor.__new__(AgentStreamExecutor)
    executor.model = MagicMock(model="m", call_stream=call_stream,
                               fallback_available=lambda: False, use_fallback=lambda: False)
    executor.agent = None
    executor.messages = []
    executor.tools = {}
    executor.system_prompt = ""
    executor.cancel_event = cancel_event
    for name in ("_validate_and_fix_messages", "_emit_event"):
        monkeypatch.setattr(executor, name, lambda *a, **k: None)
    monkeypatch.setattr(executor, "_prepare_messages", lambda: [])
    monkeypatch.setattr(executor, "_identify_complete_turns", lambda: [])
    monkeypatch.setattr(executor, "_is_thinking_enabled", lambda: False)
    return executor


def test_an_error_after_a_stop_ends_the_run_instead_of_retrying(monkeypatch):
    calls = []

    def call_stream(request):
        calls.append(1)
        raise Exception("Read timeout while streaming")

    stop = threading.Event()
    stop.set()
    with pytest.raises(AgentCancelledError):
        _executor(monkeypatch, call_stream, stop)._call_llm_stream(retry_on_empty=False)
    assert len(calls) == 1


def test_a_stop_cuts_the_retry_wait_short(monkeypatch):
    calls = []

    def call_stream(request):
        calls.append(1)
        raise Exception("Read timeout while streaming")

    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    started = time.monotonic()
    with pytest.raises(AgentCancelledError):
        _executor(monkeypatch, call_stream, stop)._call_llm_stream(retry_on_empty=False)
    assert time.monotonic() - started < 1.5  # the first wait alone is 2s
    assert len(calls) == 1
