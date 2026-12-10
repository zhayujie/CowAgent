"""ConversationStore reuses one connection per thread instead of opening two per call."""

import os
import sqlite3
import threading

import pytest

from agent.memory.conversation_store import ConversationStore


def _msg(role, text):
    return {"role": role, "content": [{"type": "text", "text": text}]}


@pytest.fixture
def store(tmp_path):
    return ConversationStore(tmp_path / "index.db")


@pytest.fixture
def connect_calls(monkeypatch):
    calls = []
    real_connect = sqlite3.connect

    def counting_connect(*args, **kwargs):
        calls.append(args[0] if args else kwargs.get("database"))
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", counting_connect)
    return calls


def _underlying(conn):
    return conn._conn


def test_repeated_calls_on_one_thread_share_a_connection(store, connect_calls):
    store.append_messages("s1", [_msg("user", "hi"), _msg("assistant", "hello")])
    for _ in range(20):
        assert store.latest_seq("s1") is not None
        store.list_sessions()
        store.load_messages("s1")

    # The first call opens the thread's connection (after the schema probe's
    # own short-lived one); every later call reuses it.
    assert len(connect_calls) == 2


def test_close_keeps_the_connection_but_discards_uncommitted_work(store):
    conn = store._connect()
    first = _underlying(conn)
    conn.execute(
        "INSERT INTO sessions (agent_id, session_id, created_at, last_active)"
        " VALUES ('', 'pending', 0, 0)"
    )
    assert conn.in_transaction
    conn.close()

    again = store._connect()
    try:
        assert _underlying(again) is first
        assert not again.in_transaction
        row = again.execute(
            "SELECT 1 FROM sessions WHERE session_id = 'pending'"
        ).fetchone()
        assert row is None
    finally:
        again.close()


def test_committed_work_survives_close(store):
    conn = store._connect()
    with conn:
        conn.execute(
            "INSERT INTO sessions (agent_id, session_id, created_at, last_active)"
            " VALUES ('', 'kept', 0, 0)"
        )
    conn.close()

    assert "kept" in store.list_session_ids()


def test_nested_call_gets_its_own_connection(store):
    outer = store._connect()
    try:
        outer.execute(
            "INSERT INTO sessions (agent_id, session_id, created_at, last_active)"
            " VALUES ('', 'outer', 0, 0)"
        )
        inner = store._connect()
        assert inner is not outer
        assert isinstance(inner, sqlite3.Connection)
        inner.close()
        # The inner close must not have rolled back the outer operation.
        assert outer.in_transaction
        outer.commit()
    finally:
        outer.close()

    assert "outer" in store.list_session_ids()


def test_each_thread_gets_its_own_connection(store):
    seen = {}

    def grab(name):
        conn = store._connect()
        seen[name] = _underlying(conn)
        conn.close()

    grab("main")
    worker = threading.Thread(target=grab, args=("worker",))
    worker.start()
    worker.join()

    assert seen["main"] is not seen["worker"]


@pytest.mark.skipif(os.name == "nt", reason="an open SQLite file cannot be moved on Windows")
def test_replaced_file_is_detected_and_schema_recreated(store, tmp_path):
    store.append_messages("before", [_msg("user", "hi")])
    old = store._connect()
    old_conn = _underlying(old)
    old.close()

    db = tmp_path / "index.db"
    for suffix in ("", "-wal", "-shm"):
        path = tmp_path / ("index.db" + suffix)
        if path.exists():
            path.rename(tmp_path / ("moved.db" + suffix))
    assert not db.exists()

    # The next call notices the file is gone, recreates the schema in a new
    # file and does not keep using the connection to the moved one.
    assert store.list_session_ids() == []
    store.append_messages("after", [_msg("user", "hello")])
    assert store.list_session_ids() == ["after"]

    conn = store._connect()
    try:
        assert _underlying(conn) is not old_conn
    finally:
        conn.close()


def test_resetting_the_schema_identity_drops_the_cached_connection(store):
    first = store._connect()
    first_conn = _underlying(first)
    first.close()

    store._schema_identity = ()

    second = store._connect()
    try:
        assert _underlying(second) is not first_conn
    finally:
        second.close()


def test_close_thread_connection_really_closes(store):
    conn = store._connect()
    underlying = _underlying(conn)
    conn.close()

    store.close_thread_connection()

    with pytest.raises(sqlite3.ProgrammingError):
        underlying.execute("SELECT 1")
    # The store keeps working with a new connection.
    assert store.list_session_ids() == []


def test_forgotten_close_falls_back_to_fresh_connections(store, connect_calls):
    leaked = store._connect()  # never closed, like `with store._connect() as conn:`
    before = len(connect_calls)

    assert store.list_session_ids() == []
    assert store.list_session_ids() == []

    # Still correct: each call opens its own connection, as before this change.
    assert len(connect_calls) > before
    leaked.close()


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="needs /proc to list open files")
def test_dropping_the_store_closes_its_file_without_waiting_for_gc(tmp_path):
    import gc

    def open_handles():
        names = []
        for fd in os.listdir("/proc/self/fd"):
            try:
                names.append(os.readlink(f"/proc/self/fd/{fd}"))
            except OSError:
                pass
        return [n for n in names if n.startswith(str(tmp_path))]

    store = ConversationStore(tmp_path / "index.db")
    store.append_messages("s1", [_msg("user", "hi")])
    assert open_handles()

    gc.disable()
    try:
        del store
        assert open_handles() == []
    finally:
        gc.enable()
