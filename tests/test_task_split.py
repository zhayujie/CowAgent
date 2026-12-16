# encoding:utf-8
"""A task splitting its work into tasks of their own, one per item, without
making the same item twice."""

import json
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.task import runner
from agent.task import store as st


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance), patch("agent.task.runner.wake_runner"):
        yield instance


@pytest.fixture
def enabled():
    with patch("config.conf", return_value={"task": {"enabled": True}}):
        yield


_FEISHU = {"channel_type": "feishu", "receiver": "u1", "session_id": "u1"}


def _scheduled_parent(store, silent=False):
    origin = {**_FEISHU, "agent_id": "dev", "trigger": "scheduled", "context_summary": "s"}
    if silent:
        origin["silent"] = True
    return store.create_task("PR review", "go over open PRs", agent_id="dev",
                             source=st.SOURCE_SCHEDULE, origin=origin,
                             notify_level="action_only", schedule_id="sch1")


def _tool(context):
    from agent.tools.task.task import TaskTool

    tool = TaskTool()
    tool.context = SimpleNamespace(_current_context=context)
    return tool


def _in_task(task):
    return {**_FEISHU, "is_task": True, "task_id": str(task["id"])}


# --- one task per key ---------------------------------------------------------------

def test_same_key_returns_the_first_task(store):
    first = store.create_task("a", "p", dedupe_key="pr:o/r#1")
    again = store.create_task("a again", "p2", dedupe_key="pr:o/r#1")
    assert again["id"] == first["id"] and again["deduped"] is True
    assert again["title"] == "a" and store.count_tasks() == 1
    assert store.find_by_key("pr:o/r#1")["id"] == first["id"]


def test_tasks_without_a_key_are_never_merged(store):
    store.create_task("a", "p")
    store.create_task("a", "p")
    assert store.count_tasks() == 2
    assert store.find_by_key("") is None


def test_a_deleted_tasks_key_can_be_used_again(store):
    first = store.create_task("a", "p", dedupe_key="issue:o/r#4")
    store.delete_task(first["id"])
    second = store.create_task("a", "p", dedupe_key="issue:o/r#4")
    assert second["id"] != first["id"] and not second.get("deduped")


def test_racing_creates_with_one_key_make_one_task(tmp_path):
    path = str(tmp_path / "tasks.db")
    stores = [st.TaskStore(path) for _ in range(4)]
    barrier = threading.Barrier(8)
    ids = []

    def create(i):
        barrier.wait()
        ids.append(stores[i % 4].create_task("t", "p", dedupe_key="pr:o/r#9@abc")["id"])

    threads = [threading.Thread(target=create, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(ids)) == 1 and stores[0].count_tasks() == 1


def test_old_databases_gain_the_new_columns(tmp_path):
    import sqlite3

    path = str(tmp_path / "tasks.db")
    st.TaskStore(path)
    conn = sqlite3.connect(path)
    conn.execute("DROP INDEX idx_tasks_dedupe_key")
    conn.execute("DROP INDEX idx_tasks_parent")
    conn.execute("ALTER TABLE tasks DROP COLUMN dedupe_key")
    conn.execute("ALTER TABLE tasks DROP COLUMN parent_id")
    conn.commit()
    conn.close()
    reopened = st.TaskStore(path)
    task = reopened.create_task("t", "p", dedupe_key="k", parent_id=3)
    assert task["dedupe_key"] == "k" and task["parent_id"] == 3


# --- splitting ----------------------------------------------------------------------

def test_split_task_carries_the_parents_agent_and_destination(store):
    parent = _scheduled_parent(store)
    child = runner.split_task(parent, "PR #1", "review PR #1", "pr:o/r#1@abc", checkpoints=["merge"])
    assert child["source"] == st.SOURCE_TASK and child["parent_id"] == parent["id"]
    assert child["agent_id"] == "dev" and child["checkpoints"] == ["merge"]
    assert child["origin"]["receiver"] == "u1"
    assert "trigger" not in child["origin"] and "context_summary" not in child["origin"]
    # Each item reports its own result; the schedule's run only reports what it did.
    assert child["notify_level"] == "all"
    assert not child.get("schedule_id")
    assert [t["id"] for t in store.list_children(parent["id"])] == [child["id"]]


def test_a_quiet_schedule_splits_off_quiet_tasks(store):
    parent = _scheduled_parent(store, silent=True)
    assert runner.split_task(parent, "t", "p", "k")["notify_level"] == "silent"


def test_other_tasks_pass_their_notify_level_down(store):
    parent = store.create_task("t", "p", source=st.SOURCE_MANUAL, notify_level="action_only")
    assert runner.split_task(parent, "t", "p", "k")["notify_level"] == "action_only"


def test_split_needs_a_key(store):
    with pytest.raises(runner.SplitRefused):
        runner.split_task(_scheduled_parent(store), "t", "p", "  ")


def test_split_tasks_cannot_split_again(store):
    child = runner.split_task(_scheduled_parent(store), "t", "p", "k")
    assert runner.task_depth(child) == 1
    with pytest.raises(runner.SplitRefused):
        runner.split_task(child, "t", "p", "k2")


def test_depth_survives_a_loop_in_parents(store, tmp_path):
    import sqlite3

    a = store.create_task("a", "p")
    b = store.create_task("b", "p", parent_id=a["id"])
    conn = sqlite3.connect(str(tmp_path / "tasks.db"))
    conn.execute("UPDATE tasks SET parent_id=? WHERE id=?", (b["id"], a["id"]))
    conn.commit()
    conn.close()
    assert runner.task_depth(store.get_task(a["id"])) >= 1


def test_a_task_splits_off_a_bounded_number(store):
    parent = _scheduled_parent(store)
    for i in range(runner.MAX_SPLIT_CHILDREN):
        runner.split_task(parent, f"t{i}", "p", f"k{i}")
    with pytest.raises(runner.SplitRefused):
        runner.split_task(parent, "one more", "p", "k-new")
    # Items it already split off still answer with their task.
    assert runner.split_task(parent, "t0", "p", "k0")["deduped"] is True
    assert store.count_children(parent["id"]) == runner.MAX_SPLIT_CHILDREN


def test_split_tasks_do_not_hold_back_the_next_firing(store, enabled):
    parent = _scheduled_parent(store)
    runner.split_task(parent, "t", "p", "k")
    store.update_task(parent["id"], status=st.DONE)
    sched = {"id": "sch1", "name": "PR review", "action": {"task_description": "go over open PRs"}}
    with patch("agent.task.origin.origin_from_scheduled_action", return_value={}):
        assert runner.handoff_scheduled_task(sched, "dev") is True
    assert store.count_tasks(schedule_id="sch1") == 2


# --- the task tool inside a background task -----------------------------------------

def test_a_background_task_splits_through_the_tool(store, enabled):
    parent = _scheduled_parent(store)
    tool = _tool(_in_task(parent))
    args = {"action": "create", "title": "PR #1", "prompt": "review PR #1", "key": "pr:o/r#1@abc"}

    made = tool.execute(args)
    assert made.status == "success" and "Created task #" in made.result
    child = store.list_children(parent["id"])[0]
    assert child["prompt"] == "review PR #1"

    again = tool.execute(args)
    assert again.status == "success" and "Not created" in again.result
    assert f"#{child['id']}" in again.result
    assert store.count_children(parent["id"]) == 1


def test_the_tool_refuses_a_split_without_a_key(store, enabled):
    parent = _scheduled_parent(store)
    result = _tool(_in_task(parent)).execute({"action": "create", "prompt": "review"})
    assert result.status == "error" and "key" in result.result
    assert store.count_children(parent["id"]) == 0


def test_a_split_task_is_told_it_cannot_split(store, enabled):
    child = runner.split_task(_scheduled_parent(store), "t", "p", "k")
    result = _tool(_in_task(child)).execute({"action": "create", "prompt": "more", "key": "k2"})
    assert result.status == "error" and "cannot split" in result.result


def test_background_tasks_still_cannot_manage_others(store, enabled):
    parent = _scheduled_parent(store)
    other = store.create_task("other", "p")
    result = _tool(_in_task(parent)).execute({"action": "cancel", "task_id": other["id"]})
    assert result.status == "error"
    assert store.get_task(other["id"])["status"] == st.QUEUED


def test_only_a_tasks_own_run_keeps_the_task_tool():
    from bridge.agent_bridge import excluded_tools_for

    assert excluded_tools_for({"is_task": True, "task_id": "7"}) == {"scheduler"}
    assert excluded_tools_for({"is_scheduled_task": True}) == {"scheduler", "task", "request_approval"}
    assert excluded_tools_for({"channel_type": "web"}) == {"request_approval"}
    assert excluded_tools_for(None) == {"request_approval"}


# --- web API ------------------------------------------------------------------------

def _call(handler, method, body=None, args=()):
    from channel.web.api import tasks as api

    with patch.object(api, "_require_auth"), \
            patch.object(api.web, "header"), \
            patch.object(api.web, "data", return_value=json.dumps(body or {}).encode()), \
            patch.object(api.web, "input", side_effect=lambda **d: SimpleNamespace(**d)):
        return json.loads(getattr(handler(), method)(*args))


def test_api_create_dedupes_by_key(store, enabled):
    from channel.web.api import tasks as api

    with patch.object(api, "_default_agent_id", return_value="a1"):
        body = {"prompt": "triage issue 4", "key": "issue:o/r#4"}
        first = _call(api.TasksHandler, "POST", body)
        again = _call(api.TasksHandler, "POST", body)
    assert first["deduped"] is False and again["deduped"] is True
    assert again["task"]["id"] == first["task"]["id"]


def test_api_detail_links_parent_and_children(store, enabled):
    from channel.web.api import tasks as api

    parent = _scheduled_parent(store)
    child = runner.split_task(parent, "PR #1", "p", "k")
    up = _call(api.TaskDetailHandler, "GET", args=(str(parent["id"]),))["task"]
    assert up["parent"] is None
    assert up["children"] == [{"id": child["id"], "title": "PR #1", "status": st.QUEUED}]
    down = _call(api.TaskDetailHandler, "GET", args=(str(child["id"]),))["task"]
    assert down["parent"]["id"] == parent["id"] and down["children"] == []
