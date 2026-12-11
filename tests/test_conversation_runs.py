"""Tests for run tracking in the conversation store: the runs table, the
messages.run_id column, and how a message picks up its run id."""

import os
import sqlite3
import sys
import contextlib
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.memory.conversation_store import ConversationStore
from common.runtime_identity import identity_scope


@contextlib.contextmanager
def _closing(store):
    """Close the store's connection before the temporary directory is removed on Windows."""
    try:
        yield store
    finally:
        store.close_thread_connection()


def _store(tmpdir):
    return ConversationStore(Path(tmpdir) / "index.db")


def _message_run_ids(db_path, session_id):
    conn = sqlite3.connect(str(db_path))
    try:
        return [
            row[0]
            for row in conn.execute(
                "SELECT run_id FROM messages WHERE session_id = ? ORDER BY seq ASC",
                (session_id,),
            ).fetchall()
        ]
    finally:
        conn.close()


def test_list_runs_agent_id_filter_scopes_or_aggregates():
    """list_runs is a global ledger view: no agent_id lists the whole team,
    an explicit agent_id scopes to one Agent (''=default)."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run("r-default", agent_id="", task_source="scheduler", task_id="t1")
        store.create_run("r-sales", agent_id="sales", task_source="scheduler", task_id="t2")
        store.create_run("r-pm", agent_id="pm", task_source="scheduler", task_id="t3")

        # No agent_id -> whole team.
        all_ids = {r["run_id"] for r in store.list_runs(task_source="scheduler")}
        assert all_ids == {"r-default", "r-sales", "r-pm"}

        # Explicit agent scopes to that Agent.
        assert {r["run_id"] for r in store.list_runs(agent_id="sales")} == {"r-sales"}
        # Empty string selects the default Agent's own rows.
        assert {r["run_id"] for r in store.list_runs(agent_id="")} == {"r-default"}


def test_list_runs_offset_pages_history():
    """offset skips the first N rows so the history list can "load more"."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        for i in range(5):
            store.create_run(f"r-{i}", task_source="scheduler", task_id="t")

        page1 = store.list_runs(task_source="scheduler", limit=2, offset=0)
        page2 = store.list_runs(task_source="scheduler", limit=2, offset=2)
        page3 = store.list_runs(task_source="scheduler", limit=2, offset=4)

        assert len(page1) == 2 and len(page2) == 2 and len(page3) == 1
        # Pages are disjoint and together cover every run exactly once.
        seen = [r["run_id"] for r in page1 + page2 + page3]
        assert sorted(seen) == [f"r-{i}" for i in range(5)]


def test_a_run_recorded_after_it_ended_keeps_its_real_duration():
    """A background task's scheduler run is written once it is over; the start
    it passes in keeps the history from showing a zero duration."""
    import time

    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        started = int(time.time()) - 42
        store.create_run("late", task_source="scheduler", task_id="t", started_at=started)
        store.finish_run("late", status="done")
        run = store.list_runs(task_source="scheduler")[0]
        assert run["started_at"] == started
        assert run["ended_at"] - run["started_at"] >= 42


def test_delete_run_removes_only_that_row():
    """delete_run drops one ledger row; others survive and it's a no-op twice."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run("keep", task_source="scheduler", task_id="t")
        store.create_run("drop", task_source="scheduler", task_id="t")

        assert store.delete_run("drop") is True
        remaining = {r["run_id"] for r in store.list_runs(task_source="scheduler")}
        assert remaining == {"keep"}

        # Deleting an already-gone / unknown id is a harmless no-op.
        assert store.delete_run("drop") is False
        assert store.delete_run("nope") is False


def test_delete_run_agent_scope_guards_cross_agent():
    """An explicit agent_id scopes the delete so one Agent can't remove
    another's run by id alone."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run("r-sales", agent_id="sales", task_source="scheduler", task_id="t")

        # Wrong agent scope: nothing removed.
        assert store.delete_run("r-sales", agent_id="pm") is False
        assert {r["run_id"] for r in store.list_runs(task_source="scheduler")} == {"r-sales"}

        # Correct scope removes it.
        assert store.delete_run("r-sales", agent_id="sales") is True
        assert store.list_runs(task_source="scheduler") == []


def test_list_runs_since_returns_only_newer_runs():
    """``since`` (epoch seconds) keeps only runs started strictly after it or
    ended at or after it, powering the client's cross-session scheduler poll
    ("anything new since I last checked?")."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run("old", task_source="scheduler", task_id="t1")
        store.finish_run("old", status="done")
        # Force distinct times so the boundary is unambiguous.
        conn = sqlite3.connect(str(Path(tmp) / "index.db"))
        try:
            conn.execute("UPDATE runs SET started_at = 100, ended_at = 150 WHERE run_id = 'old'")
            conn.commit()
        finally:
            conn.close()
        store.create_run("new", task_source="scheduler", task_id="t2")
        conn = sqlite3.connect(str(Path(tmp) / "index.db"))
        try:
            conn.execute("UPDATE runs SET started_at = 200 WHERE run_id = 'new'")
            conn.commit()
        finally:
            conn.close()

        # A run that ended at since still counts; one over before it does not.
        ids = {r["run_id"] for r in store.list_runs(task_source="scheduler", since=150)}
        assert ids == {"old", "new"}
        ids = {r["run_id"] for r in store.list_runs(task_source="scheduler", since=160)}
        assert ids == {"new"}
        # since past everything returns nothing; a running run has no end yet.
        assert store.list_runs(task_source="scheduler", since=200) == []
        # until keeps only runs started before it.
        ids = {r["run_id"] for r in store.list_runs(task_source="scheduler", until=200)}
        assert ids == {"old"}
        ids = {r["run_id"] for r in store.list_runs(task_source="scheduler", since=50, until=201)}
        assert ids == {"old", "new"}
        # No since returns both.
        both = {r["run_id"] for r in store.list_runs(task_source="scheduler")}
        assert both == {"old", "new"}


def test_list_runs_since_sees_a_run_recorded_once_it_is_over():
    """A scheduled background task records its run when it finishes, with the
    start it had; a poll that already moved past that start still sees it."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run("short", task_source="scheduler", task_id="t1", started_at=110)
        store.finish_run("short", status="done")
        store.create_run("long", task_source="scheduler", task_id="t2", started_at=100)
        store.finish_run("long", status="done")
        ids = {r["run_id"] for r in store.list_runs(task_source="scheduler", since=110)}
        assert "long" in ids


def test_get_run_detail_recovers_full_output_from_session():
    """The run keeps a short preview; detail joins back to the receiver's
    session to recover the full delivered body."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        session_id = "sess-detail"
        long_body = "L" * 1200  # longer than the 200-char run preview

        store.create_run(
            "r-detail",
            agent_id="",
            session_id=session_id,
            task_source="scheduler",
            task_id="t-1",
            extras={"task_name": "Digest", "output_preview": long_body[:200]},
        )
        # Mimic remember_scheduled_output: a [SCHEDULED] user turn + assistant body.
        store.append_messages(
            session_id,
            [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "[SCHEDULED] run it"}],
                    "run_id": "r-detail",
                },
                {
                    "role": "assistant",
                    "content": [{"type": "text", "text": long_body}],
                    "run_id": "r-detail",
                },
            ],
        )

        detail = store.get_run_detail("r-detail")
        assert detail is not None
        assert detail["task_name"] == "Digest"
        assert detail["full_output"] == long_body  # full body, not the 200 preview
        assert len(detail["output_preview"]) == 200


def test_get_run_detail_falls_back_when_session_pruned():
    """No session copy (pruned or never injected) -> full_output is None and the
    caller falls back to the stored preview."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run(
            "r-nopreview",
            agent_id="",
            session_id="sess-gone",
            task_source="scheduler",
            task_id="t-2",
            extras={"output_preview": "short peek"},
        )
        detail = store.get_run_detail("r-nopreview")
        assert detail is not None
        assert detail["full_output"] is None
        assert detail["output_preview"] == "short peek"


def test_get_run_detail_unknown_run_is_none():
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        assert store.get_run_detail("does-not-exist") is None


def test_runs_table_and_message_column_exist():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "index.db"
        ConversationStore(db).close_thread_connection()
        conn = sqlite3.connect(str(db))
        try:
            run_cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
            assert {
                "run_id", "agent_id", "user_id", "session_id", "parent_run_id",
                "task_id", "task_source", "status", "started_at", "ended_at",
                "error", "extras",
            } <= run_cols
            msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
            assert "run_id" in msg_cols
        finally:
            conn.close()


def test_create_run_is_idempotent():
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        assert store.create_run("r1", agent_id="sales", session_id="s1") is True
        # A retried entry point must not duplicate the row or reset its fields.
        assert store.create_run("r1", agent_id="other") is False
        run = store.get_run("r1")
        assert run["agent_id"] == "sales"
        assert run["status"] == "running"
        assert run["ended_at"] is None


def test_finish_run_sets_status_and_merges_extras():
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run("r1", session_id="s1", extras={"a": 1})
        assert store.finish_run("r1", status="done", extras={"b": 2}) is True
        run = store.get_run("r1")
        assert run["status"] == "done"
        assert run["ended_at"] is not None
        assert run["extras"] == {"a": 1, "b": 2}
        # Finishing a run that does not exist reports failure rather than raising.
        assert store.finish_run("missing", status="done") is False


def test_external_task_handle_is_free_form_text():
    """task_id/task_source must hold an external id, not a foreign key we own."""
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run(
            "r1", session_id="s1", task_id="T-260826-001", task_source="linkai"
        )
        found = store.list_runs(task_source="linkai", task_id="T-260826-001")
        assert [r["run_id"] for r in found] == ["r1"]


def test_list_runs_filters_parent_and_session():
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.create_run("root", session_id="s1")
        store.create_run("child_a", session_id="s1", parent_run_id="root")
        store.create_run("child_b", session_id="s1", parent_run_id="root")
        store.create_run("other", session_id="s2")

        children = store.list_runs(parent_run_id="root")
        assert {r["run_id"] for r in children} == {"child_a", "child_b"}

        # parent_run_id="" selects top-level runs only.
        top_level = {r["run_id"] for r in store.list_runs(parent_run_id="")}
        assert top_level == {"root", "other"}

        s1 = {r["run_id"] for r in store.list_runs(session_id="s1")}
        assert s1 == {"root", "child_a", "child_b"}


def test_append_messages_records_explicit_run_id():
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.append_messages(
            "s1", [{"role": "user", "content": "hi"}], run_id="r1"
        )
        assert _message_run_ids(Path(tmp) / "index.db", "s1") == ["r1"]


def test_append_messages_falls_back_to_ambient_run_id():
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        with identity_scope(run_id="ambient"):
            store.append_messages("s1", [{"role": "user", "content": "hi"}])
        assert _message_run_ids(Path(tmp) / "index.db", "s1") == ["ambient"]


def test_per_message_run_id_overrides_batch():
    with tempfile.TemporaryDirectory() as tmp, _closing(_store(tmp)) as store:
        store.append_messages(
            "s1",
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "yo", "run_id": "special"},
            ],
            run_id="batch",
        )
        assert _message_run_ids(Path(tmp) / "index.db", "s1") == ["batch", "special"]


def test_legacy_db_is_migrated():
    """A database predating run tracking gains the runs table and the run_id
    column, and its existing rows default to an empty run id."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "index.db"
        conn = sqlite3.connect(str(db))
        conn.executescript(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, created_at INTEGER,
                last_active INTEGER, msg_count INTEGER DEFAULT 0
            );
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,
                seq INTEGER, role TEXT, content TEXT, created_at INTEGER,
                UNIQUE(session_id, seq)
            );
            INSERT INTO sessions VALUES ('old', 1, 1, 1);
            INSERT INTO messages (session_id, seq, role, content, created_at)
                VALUES ('old', 0, 'user', '"legacy"', 1);
            """
        )
        conn.commit()
        conn.close()

        ConversationStore(db).close_thread_connection()

        conn = sqlite3.connect(str(db))
        try:
            assert conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='runs'"
            ).fetchone()
            msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
            assert "run_id" in msg_cols
            old = conn.execute(
                "SELECT run_id FROM messages WHERE session_id = 'old'"
            ).fetchone()[0]
            assert old == ""
        finally:
            conn.close()


def test_legacy_runs_table_of_a_different_shape_is_set_aside():
    """An earlier feature shipped a differently shaped runs table. It must be
    moved aside -- not left to abort schema init -- and its rows kept.
    """
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "index.db"
        conn = sqlite3.connect(str(db))
        conn.executescript(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, created_at INTEGER,
                last_active INTEGER, msg_count INTEGER DEFAULT 0
            );
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,
                seq INTEGER, role TEXT, content TEXT, created_at INTEGER,
                UNIQUE(session_id, seq)
            );
            CREATE TABLE runs (
                run_id TEXT PRIMARY KEY, goal TEXT, trigger_type TEXT
            );
            CREATE INDEX idx_runs_goal ON runs (goal);
            INSERT INTO runs VALUES ('old-run', 'ship it', 'message');
            INSERT INTO sessions VALUES ('s1', 1, 1, 1);
            """
        )
        conn.commit()
        conn.close()

        store = ConversationStore(db)

        # History opens, and run tracking is live on the correct schema.
        assert store.list_sessions()["total"] == 1
        assert store._runs_ready is True
        assert store.create_run("new-run", session_id="s1") is True

        conn = sqlite3.connect(str(db))
        try:
            run_cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
            assert "task_source" in run_cols
            # The old rows survive under the backup name.
            backup = conn.execute(
                "SELECT goal FROM runs_legacy_backup WHERE run_id = 'old-run'"
            ).fetchone()
            assert backup[0] == "ship it"
        finally:
            conn.close()
        store.close_thread_connection()


def test_history_opens_even_when_run_setup_fails(monkeypatch):
    """Runs are auxiliary: whatever goes wrong setting them up, conversation
    history must still open and run bookkeeping must degrade to a no-op.
    """
    import agent.memory.conversation_store as cs

    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "index.db"
        seed = ConversationStore(db)
        seed.append_messages(
            "s1", [{"role": "user", "content": "keep me"}], channel_type="web"
        )
        del seed

        monkeypatch.setattr(cs, "_RUNS_DDL", "CREATE INDEX x ON does_not_exist(y);")
        store = ConversationStore(db)

        assert store._runs_ready is False
        assert store.list_sessions()["total"] == 1
        assert store.load_messages("s1")[0]["content"] == "keep me"
        # Every run entry point degrades quietly rather than raising.
        assert store.create_run("r1", session_id="s1") is False
        assert store.finish_run("r1") is False
        assert store.update_run_extras("r1", {"a": 1}) is False
        assert store.get_run("r1") is None
        assert store.list_runs() == []
        store.close_thread_connection()
