"""Regression tests for folding every Agent's conversations into the one
global ``index.db`` (the default Agent's file), told apart by an ``agent_id``
column.

Covers the three real-world upgrade paths the migration must survive:

1. **Single-Agent upgrade** — the vast majority. The lone (default) Agent's
   existing rows must keep working with zero data movement; they simply gain an
   empty ``agent_id`` that reads back as the default Agent.
2. **Multi-Agent merge with a shared session_id** — the hard case. Two Agents
   that used the same ``session_id`` in separate files must land in the global
   file without colliding, thanks to the composite ``(agent_id, session_id)``
   key.
3. **Idempotent re-run** — a second startup must not double-import or corrupt
   anything; the ``_migration_meta`` marker and the archived source tables both
   guard against it.
"""

import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest

from agent.memory import (
    clear_conversation_store_cache,
    get_conversation_store,
    migrate_conversations_to_global,
)
from agent.registry import AgentProfile, AgentRegistry, set_agent_registry


def _message(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def _seed_legacy_db(workspace: Path, session_id: str, text: str) -> None:
    """Write a pre-global (old-schema) conversation DB into a workspace.

    Uses the single-column primary key and no ``agent_id`` column, i.e. exactly
    what a database created before this feature looks like.
    """
    db_dir = workspace / "memory" / "long-term"
    db_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_dir / "index.db"))
    try:
        conn.executescript(
            """
            CREATE TABLE sessions (
                session_id        TEXT PRIMARY KEY,
                channel_type      TEXT NOT NULL DEFAULT '',
                title             TEXT NOT NULL DEFAULT '',
                context_start_seq INTEGER NOT NULL DEFAULT 0,
                created_at        INTEGER NOT NULL,
                last_active       INTEGER NOT NULL,
                msg_count         INTEGER NOT NULL DEFAULT 0,
                pinned            INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE messages (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                seq        INTEGER NOT NULL,
                role       TEXT NOT NULL,
                content    TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                extras     TEXT NOT NULL DEFAULT '',
                run_id     TEXT NOT NULL DEFAULT '',
                UNIQUE (session_id, seq)
            );
            """
        )
        conn.execute(
            "INSERT INTO sessions (session_id, channel_type, created_at, last_active, msg_count) "
            "VALUES (?, 'feishu', 1, 1, 1)",
            (session_id,),
        )
        conn.execute(
            "INSERT INTO messages (session_id, seq, role, content, created_at) "
            "VALUES (?, 0, 'user', ?, 1)",
            (session_id, f'[{{"type":"text","text":"{text}"}}]'),
        )
        conn.commit()
    finally:
        conn.close()


def _install_registry(tmp_path, agent_ids, default_id):
    registry = AgentRegistry(
        [AgentProfile(a, a.title(), str(tmp_path / a)) for a in agent_ids],
        default_agent_id=default_id,
    )
    set_agent_registry(registry)
    clear_conversation_store_cache()
    return registry


@pytest.fixture
def restore_registry():
    yield
    # ``None`` rather than the instance from before the test: set_agent_registry
    # pins process-wide, so putting that instance back would leave configuration
    # changes ignored and every later test resolving to this test's workspace.
    set_agent_registry(None)
    clear_conversation_store_cache()


def test_single_agent_upgrade_keeps_history_with_zero_movement(tmp_path, restore_registry):
    # One default Agent with a legacy DB already holding a conversation.
    _install_registry(tmp_path, ["default"], "default")
    default_ws = tmp_path / "default"
    _seed_legacy_db(default_ws, "user-1", "hello")

    migrate_conversations_to_global(kickoff_async=False)

    store = get_conversation_store(str(default_ws))
    # The row is still there, read back through the (now agent-scoped) store.
    msgs = store.load_messages("user-1")
    assert msgs and msgs[0]["content"][0]["text"] == "hello"
    # The default Agent scopes to "" and the file did not move.
    assert store._agent_id == ""
    assert Path(store._db_path) == default_ws / "memory" / "long-term" / "index.db"


def test_adding_agent_to_legacy_db_requires_restart_to_append(tmp_path, restore_registry, caplog, monkeypatch):
    default_ws = tmp_path / "default"
    registry = _install_registry(tmp_path, ["default"], "default")
    _seed_legacy_db(default_ws, "shared", "before adding research")
    migrate_conversations_to_global(kickoff_async=False)
    default_store = get_conversation_store(str(default_ws))
    assert default_store.latest_seq("shared") == 0

    # The console replaces the live roster without restarting the process.
    research = AgentProfile("research", "Research", str(tmp_path / "research"))
    set_agent_registry(AgentRegistry([*registry.list(), research], default_agent_id="default"))
    research_store = get_conversation_store(research.workspace)
    monkeypatch.setattr("common.log.logger.propagate", True)
    with caplog.at_level("ERROR", logger="log"):
        assert research_store.append_messages("shared", [_message("from research")]) is False
        assert research_store.append_messages("brand-new", [_message("another session")]) is False
    assert any("restart" in message.lower() and "research" in message for message in caplog.messages)
    assert research_store.list_sessions()["total"] == 0
    assert research_store.load_messages("shared") == []
    assert research_store.load_messages("brand-new") == []
    assert default_store.append_messages("shared", [_message("after adding research")])
    with closing(sqlite3.connect(default_store._db_path)) as conn:
        assert [row[1] for row in conn.execute("PRAGMA table_info(sessions)") if row[5]] == ["session_id"]

    clear_conversation_store_cache()
    migrate_conversations_to_global(kickoff_async=False)
    default_store = get_conversation_store(str(default_ws))
    research_store = get_conversation_store(research.workspace)
    assert research_store.append_messages("shared", [_message("from research")])
    assert [m["content"][0]["text"] for m in research_store.load_messages("shared")] == [
        "from research",
    ]
    assert [m["content"][0]["text"] for m in default_store.load_messages("shared")] == [
        "before adding research", "after adding research",
    ]


def test_multi_agent_merge_survives_shared_session_id(tmp_path, restore_registry):
    # Default + one secondary Agent, both with a legacy DB, both using the SAME
    # session_id -- the collision the composite key exists to handle.
    _install_registry(tmp_path, ["default", "research"], "default")
    default_ws = tmp_path / "default"
    research_ws = tmp_path / "research"
    _seed_legacy_db(default_ws, "shared", "from-default")
    _seed_legacy_db(research_ws, "shared", "from-research")

    migrate_conversations_to_global(kickoff_async=False)

    default_store = get_conversation_store(str(default_ws))
    research_store = get_conversation_store(str(research_ws))

    # Same session_id, no collision: each Agent reads its own message.
    assert default_store.load_messages("shared")[0]["content"][0]["text"] == "from-default"
    assert research_store.load_messages("shared")[0]["content"][0]["text"] == "from-research"
    # Both back onto the one global file.
    global_db = default_ws / "memory" / "long-term" / "index.db"
    assert Path(default_store._db_path) == global_db
    assert Path(research_store._db_path) == global_db

    # The secondary Agent's source tables were archived, not dropped, and the
    # merge was marked done so it never repeats.
    src = sqlite3.connect(str(research_ws / "memory" / "long-term" / "index.db"))
    try:
        tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        src.close()
    assert any(t.startswith("sessions_migrated_") for t in tables)
    assert "sessions" not in tables  # renamed aside


def test_changing_default_keeps_each_agents_history(tmp_path, restore_registry):
    agents = ["primary", "research", "editor"]
    _install_registry(tmp_path, agents, "primary")
    for owner in agents:
        _seed_legacy_db(tmp_path / owner, "shared", owner)
    migrate_conversations_to_global(kickoff_async=False)

    def store(owner):
        return get_conversation_store(tmp_path / owner)

    assert store("research").append_messages("private", [_message("research only")])
    expected = {owner: [_message(owner)] for owner in agents}
    for default in ("research", "research", "primary"):
        _install_registry(tmp_path, agents, default)
        migrate_conversations_to_global(kickoff_async=False)
        assert get_conversation_store().load_messages("shared") == expected[default]
        for owner in agents:
            assert store(owner).load_messages("shared") == expected[owner]
            assert store(owner).load_messages("private") == (
                [_message("research only")] if owner == "research" else []
            )
        question = _message(f"next message for {default}")
        assert get_conversation_store().append_messages("shared", [question])
        expected[default].append(question)


def test_promoted_agents_first_append_waits_for_its_old_history(tmp_path, restore_registry, monkeypatch):
    from agent.memory import conversation_store as cs

    agents = ["primary", "research"]
    _install_registry(tmp_path, agents, "primary")
    old, new = _message("previous"), _message("new")
    assert get_conversation_store(tmp_path / "research").append_messages("shared", [old])

    _install_registry(tmp_path, agents, "research")
    merge = cs._merge_one_agent
    copying, resume = threading.Event(), threading.Event()

    def pause(*args):
        copying.set()
        assert resume.wait(5)
        merge(*args)

    monkeypatch.setattr(cs, "_merge_one_agent", pause)
    migrate_conversations_to_global()
    assert copying.wait(5)
    promoted = get_conversation_store()
    started, done = threading.Event(), threading.Event()

    def append():
        started.set()
        if promoted.append_messages("shared", [new]):
            done.set()

    writer = threading.Thread(target=append, daemon=True)
    writer.start()
    try:
        assert started.wait(5)
        overtook_import = done.wait(0.2)
    finally:
        resume.set()
        writer.join(5)
    assert done.is_set() and not overtook_import
    assert promoted.load_messages("shared") == [old, new]


def test_promoted_agent_retries_the_previous_globals_failed_copy(tmp_path, restore_registry, monkeypatch):
    from agent.memory import conversation_store as cs

    agents = ["primary", "research"]
    _install_registry(tmp_path, agents, "primary")
    old, new = _message("previous"), _message("new")
    assert get_conversation_store(tmp_path / "research").append_messages("shared", [old])
    _install_registry(tmp_path, agents, "research")

    def fail(*args):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(cs, "_merge_one_agent", fail)
        migrate_conversations_to_global(kickoff_async=False)
        promoted = get_conversation_store()
        assert not promoted.append_messages("shared", [new])

    assert promoted.append_messages("shared", [new])
    assert promoted.load_messages("shared") == [old, new]


def test_first_append_waits_for_secondary_import(tmp_path, restore_registry, monkeypatch):
    from agent.memory import conversation_store as cs

    _install_registry(tmp_path, ["default", "research", "other"], "default")
    workspace = tmp_path / "research"
    old = [_message("old question"), {"role": "assistant", "content": "old answer"}]
    new = _message("new question")
    source = cs.ConversationStore(workspace / "memory" / "long-term" / "index.db")
    assert source.append_messages("shared", old)
    source.close_thread_connection()

    copying = threading.Event()
    resume = threading.Event()
    merge = cs._merge_one_agent
    workers = []

    def paused_merge(*args):
        workers.append(threading.current_thread())
        copying.set()
        assert resume.wait(5)
        return merge(*args)

    monkeypatch.setattr(cs, "_merge_one_agent", paused_merge)
    migrate_conversations_to_global()
    assert copying.wait(5)
    research = get_conversation_store(str(workspace))
    started = threading.Event()
    written = threading.Event()

    def append():
        started.set()
        if research.append_messages("shared", [new]):
            written.set()

    writer = threading.Thread(target=append, daemon=True)
    writer.start()
    try:
        assert started.wait(5)
        # An Agent with no source to import can still write.
        other = get_conversation_store(str(tmp_path / "other"))
        assert other.append_messages("shared", [_message("unrelated")])
        overtook_import = written.wait(0.2)
    finally:
        resume.set()
        workers[0].join(5)
        writer.join(5)

    assert not workers[0].is_alive() and written.is_set()
    assert research.load_messages("shared") == old + [new]
    assert not overtook_import
    assert research.list_sessions()["sessions"][0]["msg_count"] == 3
    clear_conversation_store_cache()
    migrate_conversations_to_global(kickoff_async=False)
    assert get_conversation_store(str(workspace)).load_messages("shared") == old + [new]


def test_failed_import_releases_waiters_and_can_retry(tmp_path, restore_registry, monkeypatch):
    from agent.memory import conversation_store as cs

    _install_registry(tmp_path, ["default", "research"], "default")
    workspace = tmp_path / "research"
    _seed_legacy_db(workspace, "shared", "original")
    key = (get_conversation_store()._db_path, "research")
    gates = []

    def fail_copy(*args):
        gates.append(cs._pending_imports[key])
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(cs, "_merge_one_agent", fail_copy)
        migrate_conversations_to_global(kickoff_async=False)

    assert gates[0].is_set()
    assert key not in cs._pending_imports
    # The service keeps running after the failed copy. The source already
    # owns sequence zero when a new question arrives before the next startup.
    research = get_conversation_store(str(workspace))
    assert research.append_messages("shared", [_message("new question")])
    assert research.load_messages("shared") == [_message("original"), _message("new question")]
    clear_conversation_store_cache()
    migrate_conversations_to_global(kickoff_async=False)
    research = get_conversation_store(str(workspace))
    assert research.load_messages("shared") == [_message("original"), _message("new question")]
    assert research.list_sessions()["sessions"][0]["msg_count"] == 2


def test_repeated_import_failure_reserves_the_source_sequences(tmp_path, restore_registry, monkeypatch):
    from agent.memory import conversation_store as cs

    _install_registry(tmp_path, ["default", "research", "other"], "default")
    workspace = tmp_path / "research"
    _seed_legacy_db(workspace, "shared", "original")
    _seed_legacy_db(tmp_path / "other", "shared", "unrelated")
    merge = cs._merge_one_agent

    def fail_research(conn, src_path, agent_id, default_id):
        if agent_id == "research":
            raise sqlite3.OperationalError("database is locked")
        merge(conn, src_path, agent_id, default_id)

    new = _message("new question")
    with monkeypatch.context() as patch:
        patch.setattr(cs, "_merge_one_agent", fail_research)
        migrate_conversations_to_global(kickoff_async=False)
        research = get_conversation_store(str(workspace))
        assert research.append_messages("shared", [new]) is False
        assert research.latest_seq("shared") is None
        other = get_conversation_store(str(tmp_path / "other"))
        assert other.append_messages("shared", [new])
        assert other.load_messages("shared") == [_message("unrelated"), new]

    # An unavailable source must not be replaced with an empty attached DB.
    source = workspace / "memory" / "long-term" / "index.db"
    offline = source.rename(source.with_suffix(".offline"))
    assert research.append_messages("shared", [new]) is False
    assert not source.exists()
    offline.rename(source)

    clear_conversation_store_cache()
    migrate_conversations_to_global(kickoff_async=False)
    research = get_conversation_store(str(workspace))
    assert research.load_messages("shared") == [_message("original")]
    assert research.append_messages("shared", [new])
    assert research.load_messages("shared") == [_message("original"), new]


def test_concurrent_writers_share_one_import_retry(tmp_path, restore_registry, monkeypatch):
    from agent.memory import conversation_store as cs

    _install_registry(tmp_path, ["default", "research"], "default")
    workspace = tmp_path / "research"
    _seed_legacy_db(workspace, "shared", "original")
    merge = cs._merge_one_agent
    attempts = []
    retrying = threading.Event()
    resume = threading.Event()

    def retry_copy(*args):
        attempts.append(threading.current_thread())
        if len(attempts) == 1:
            raise sqlite3.OperationalError("database is locked")
        retrying.set()
        assert resume.wait(5)
        merge(*args)

    monkeypatch.setattr(cs, "_merge_one_agent", retry_copy)
    migrate_conversations_to_global(kickoff_async=False)
    research = get_conversation_store(str(workspace))
    written = []

    def append(text):
        written.append(research.append_messages("shared", [_message(text)]))

    first = threading.Thread(target=append, args=("first",), daemon=True)
    second = threading.Thread(target=append, args=("second",), daemon=True)
    first.start()
    try:
        assert retrying.wait(5)
        gate = cs._pending_imports[(research._db_path, "research")]
        waiting = threading.Event()
        wait = gate.wait

        def joined_retry():
            waiting.set()
            return wait(5)

        monkeypatch.setattr(gate, "wait", joined_retry)
        second.start()
        assert waiting.wait(5)
    finally:
        resume.set()
        first.join(5)
        if second.ident is not None:
            second.join(5)
    assert written == [True, True]
    assert len(attempts) == 2
    history = research.load_messages("shared")
    assert history[0] == _message("original")
    assert sorted(m["content"][0]["text"] for m in history[1:]) == ["first", "second"]


def test_merge_is_idempotent_across_restarts(tmp_path, restore_registry):
    _install_registry(tmp_path, ["default", "research"], "default")
    default_ws = tmp_path / "default"
    research_ws = tmp_path / "research"
    _seed_legacy_db(default_ws, "d1", "default-msg")
    _seed_legacy_db(research_ws, "r1", "research-msg")

    # First startup.
    migrate_conversations_to_global(kickoff_async=False)
    # Second startup: must be a no-op, never double-import.
    clear_conversation_store_cache()
    migrate_conversations_to_global(kickoff_async=False)

    research_store = get_conversation_store(str(research_ws))
    msgs = research_store.load_messages("r1")
    # Exactly one message, not duplicated by the second run.
    assert len(msgs) == 1
    assert msgs[0]["content"][0]["text"] == "research-msg"

    # The marker records the completed merge.
    global_db = default_ws / "memory" / "long-term" / "index.db"
    conn = sqlite3.connect(str(global_db))
    try:
        marked = conn.execute(
            "SELECT 1 FROM _migration_meta WHERE key = 'merged_agent:research'"
        ).fetchone()
    finally:
        conn.close()
    assert marked is not None


def test_multi_agent_secondary_writes_never_split_into_source(tmp_path, restore_registry):
    """Regression for the pm-agent split: on a multi-Agent install, a secondary
    Agent's writes must land in the global file even when the store is opened by
    its own workspace path. Never in the soon-to-be-archived source file, which
    would resurface as empty recreated tables + orphaned rows."""
    _install_registry(tmp_path, ["default", "pm-agent"], "default")
    default_ws = tmp_path / "default"
    # pm-agent's real workspace under agents/<id>/, matching the registry layout.
    pm_ws = tmp_path / "pm-agent"

    store = get_conversation_store(str(pm_ws))
    store.append_messages("s-new", [_message("written after global cutover")])

    # It wrote to the GLOBAL file, tagged pm-agent...
    global_db = default_ws / "memory" / "long-term" / "index.db"
    assert Path(store._db_path) == global_db
    assert store._agent_id == "pm-agent"
    assert store.load_messages("s-new")[0]["content"][0]["text"] == "written after global cutover"

    # ...and did NOT create a stray conversation DB in pm-agent's own workspace.
    assert not (pm_ws / "memory" / "long-term" / "index.db").exists()


def test_unmatched_agents_layout_workspace_binds_global_by_derived_id(tmp_path, restore_registry):
    """A workspace the registry doesn't claim but that sits under agents/<id>/
    still binds to the global file, with the id derived from the path — never
    its own (archivable) file."""
    # Two agents so we're firmly in the multi-Agent regime.
    _install_registry(tmp_path, ["default", "pm-agent"], "default")
    default_ws = tmp_path / "default"
    # A workspace not in the registry, laid out as agents/ghost/.
    ghost_ws = tmp_path / "agents" / "ghost"

    store = get_conversation_store(str(ghost_ws))
    global_db = default_ws / "memory" / "long-term" / "index.db"
    assert Path(store._db_path) == global_db
    assert store._agent_id == "ghost"  # derived from the agents/<id>/ layout
    assert not (ghost_ws / "memory" / "long-term" / "index.db").exists()


def test_secondary_agent_store_binds_global_even_under_identity_scope(tmp_path, restore_registry):
    """Regression for the pm-agent split: opening the store while the ambient
    RuntimeIdentity is a NON-default Agent (as AgentInitializer does mid-turn)
    must still bind the global default file — not that Agent's own, soon-to-be-
    archived source DB. The bug was `_default_db_path()` resolving through the
    routing-aware config, which returned the routed Agent's file."""
    from common.runtime_identity import identity_scope

    _install_registry(tmp_path, ["default", "pm-agent"], "default")
    default_ws = tmp_path / "default"
    pm_ws = tmp_path / "pm-agent"
    global_db = default_ws / "memory" / "long-term" / "index.db"

    # Explicit workspace, under a pm-agent identity scope.
    with identity_scope(agent_id="pm-agent"):
        s1 = get_conversation_store(str(pm_ws))
        # No-arg, routing-aware, also under the pm-agent scope.
        s2 = get_conversation_store()

    for s in (s1, s2):
        assert Path(s._db_path) == global_db, f"bound {s._db_path}, expected global"
        assert s._agent_id == "pm-agent"
    assert not (pm_ws / "memory" / "long-term" / "index.db").exists()


def test_failed_key_upgrade_leaves_secondary_history_for_retry(tmp_path, restore_registry, monkeypatch):
    _install_registry(tmp_path, ["default", "research"], "default")
    _seed_legacy_db(tmp_path / "default", "shared", "original")
    _seed_legacy_db(tmp_path / "research", "shared", "secondary")
    store = get_conversation_store()

    def fail_upgrade(conn):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_ensure_composite_key", fail_upgrade)
        migrate_conversations_to_global(kickoff_async=False)

    # The old keys would silently reject both rows for the second Agent.
    source = tmp_path / "research" / "memory" / "long-term" / "index.db"
    with closing(sqlite3.connect(source)) as conn:
        assert conn.execute("SELECT session_id, seq FROM messages").fetchall() == [("shared", 0)]
    assert store.load_messages("shared")[0]["content"] == _message("original")["content"]

    # A completion marker left by the failed attempt would prevent this retry.
    clear_conversation_store_cache()
    migrate_conversations_to_global(kickoff_async=False)
    research = get_conversation_store(str(tmp_path / "research"))
    assert [m["content"] for m in research.load_messages("shared")] == [_message("secondary")["content"]]
