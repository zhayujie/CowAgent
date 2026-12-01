# encoding:utf-8
"""The inbox's unread results: finished tasks the user has not opened yet."""

import json
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.task import store as st


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


def _finish(store, title, status=st.DONE, at=None, **create):
    task = store.create_task(title, "p", **create)
    store.update_task(task["id"], status=status, finished_at=at or time.time(),
                      result="all good" if status == st.DONE else "", error="boom" if status == st.FAILED else "")
    return task["id"]


def test_finished_tasks_are_unread_until_opened(store):
    done = _finish(store, "done")
    failed = _finish(store, "failed", status=st.FAILED)
    store.create_task("still queued", "p")
    assert {t["id"] for t in store.list_unread_results()} == {done, failed}
    assert store.count_unread_results() == 2

    assert store.mark_read(done) == 1
    assert store.mark_read(done) == 0
    assert [t["id"] for t in store.list_unread_results()] == [failed]


def test_a_task_that_runs_again_is_unread_again(store):
    task_id = _finish(store, "weekly", at=time.time() - 60)
    store.mark_read(task_id)
    assert store.count_unread_results() == 0
    store.update_task(task_id, status=st.DONE, finished_at=time.time() + 1)
    assert [t["id"] for t in store.list_unread_results()] == [task_id]


def test_old_and_silent_results_stay_out(store):
    _finish(store, "last month", at=time.time() - (st.UNREAD_RESULT_DAYS + 1) * 86400)
    _finish(store, "quiet", notify_level="silent")
    _finish(store, "cancelled", status=st.CANCELLED)
    kept = _finish(store, "scheduled", source=st.SOURCE_SCHEDULE, notify_level="action_only")
    assert [t["id"] for t in store.list_unread_results()] == [kept]


def test_mark_all_read_leaves_the_board_order(store):
    a = _finish(store, "a")
    b = _finish(store, "b")
    before = {t["id"]: t["updated_at"] for t in store.list_tasks()}
    assert store.mark_read() == 2
    assert store.count_unread_results() == 0
    assert {t["id"]: t["updated_at"] for t in store.list_tasks()} == before
    assert store.get_task(a)["read_at"] >= store.get_task(a)["finished_at"]
    assert store.get_task(b)["read_at"] > 0


def test_an_existing_database_gets_the_column(tmp_path):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL DEFAULT '',"
                 " status TEXT NOT NULL DEFAULT 'queued', notify_level TEXT NOT NULL DEFAULT 'all',"
                 " updated_at REAL NOT NULL DEFAULT 0, finished_at REAL NOT NULL DEFAULT 0)")
    conn.execute("INSERT INTO tasks (title, status, finished_at) VALUES ('old', 'done', ?)", (time.time(),))
    conn.commit()
    conn.close()

    store = st.TaskStore(path)
    assert store.count_unread_results() == 1
    st.TaskStore(path)  # opening again adds nothing twice
    assert store.mark_read() == 1


def _call(handler, method, body=None, params=None, args=()):
    from channel.web.api import tasks as api

    with patch.object(api, "_require_auth"), \
            patch.object(api.web, "header"), \
            patch.object(api.web, "data", return_value=json.dumps(body or {}).encode()), \
            patch.object(api.web, "input", side_effect=lambda **d: SimpleNamespace(**{**d, **(params or {})})):
        return json.loads(getattr(handler(), method)(*args))


def test_the_preview_is_plain_text():
    from channel.web.api.tasks import _plain_preview

    text = "## Weekly\n\n**Done** in `notes_demo.txt`:\n- see [the plan](result/plan.md)\n1. ship"
    assert _plain_preview(text) == "Weekly Done in notes_demo.txt: see the plan ship"


def test_inbox_api_lists_reads_and_counts(store):
    from channel.web.api import tasks as api

    done = _finish(store, "report")
    failed = _finish(store, "push", status=st.FAILED)
    with patch("config.conf", return_value={"task": {"enabled": True}}), \
            patch.object(api, "_default_agent_id", return_value="a1"):
        inbox = _call(api.TaskInboxHandler, "GET")
        assert inbox["unread"] == 2
        previews = {r["id"]: r["preview"] for r in inbox["results"]}
        assert previews == {done: "all good", failed: "boom"}
        assert _call(api.TaskSummaryHandler, "GET")["unread_results"] == 2

        assert _call(api.TaskActionHandler, "POST", args=(str(done), "read"))["status"] == "success"
        assert [r["id"] for r in _call(api.TaskInboxHandler, "GET")["results"]] == [failed]

        assert _call(api.TaskInboxHandler, "POST")["marked"] == 1
        assert _call(api.TaskInboxHandler, "GET")["unread"] == 0
