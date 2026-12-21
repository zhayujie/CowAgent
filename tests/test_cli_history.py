"""Aggregate history reporting through the terminal CLI."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import CliRunner

from agent.memory.conversation_store import ConversationStore
from cli.cli import main
from cli.commands import history
from common.state_dir import memory_index_db

NOW = 1800000000
DAY = 86400


@pytest.fixture
def install(tmp_path, monkeypatch):
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    workspace = tmp_path / "test #1 ? &" if os.name != "nt" else tmp_path / "test #1 &"
    workspace.mkdir()
    (tmp_path / "config.json").write_text(json.dumps({"agent_workspace": str(workspace)}), encoding="utf-8-sig")
    (workspace / "agents").mkdir()
    # The roster overrides config.json. The default agent owns the shared DB.
    (workspace / "agents" / "team.json").write_text(json.dumps({
        "default_agent_id": "lead",
        "agents": [{"id": "lead", "workspace": str(workspace / "shared")}, {"id": "support"}],
    }), encoding="utf-8")
    return memory_index_db(base=workspace / "shared", ensure=False)


def run(*args):
    return CliRunner().invoke(main, ["history", *args])


def get(*args):
    result = run(*args, "--json")
    assert result.exit_code == 0, (result.output, result.exception)
    assert "PRIVATE" not in result.output
    return json.loads(result.output)


def seed(path, owner, rows):
    store = ConversationStore(path, agent_id=owner)
    try:
        for sid, channel, n in rows:
            assert store.append_messages(sid, [{"role": "user", "content": "PRIVATE"}] * n, channel_type=channel)
    finally:
        store.close_thread_connection()


def test_idle_report_uses_activity_and_counts_actual_rows(install, monkeypatch):
    seed(install, "", [
        ("PRIVATE-old", "feishu", 5), ("PRIVATE-edge", "feishu", 2),
        ("PRIVATE-recent", "weixin", 4), ("PRIVATE-api", "openai_api", 3),
        ("browser", "web", 9), ("hidden", "task", 8), ("internal", "agent", 7),
        ("unknown", "", 6), ("plugin", "PRIVATE-channel", 4),
    ])
    with closing(sqlite3.connect(install)) as db, db:
        db.execute("UPDATE sessions SET title='PRIVATE-title', msg_count=999, created_at=?, last_active=?",
                   (NOW - 100 * DAY, NOW))
        db.execute("UPDATE sessions SET last_active=? WHERE session_id='PRIVATE-old'", (NOW - 30 * DAY - 1,))
        db.execute("UPDATE sessions SET last_active=? WHERE session_id='PRIVATE-edge'", (NOW - 30 * DAY,))
    monkeypatch.setattr(history, "time", lambda: NOW)
    result = get("--idle-days", "30", "--idle-days", "7", "--idle-days", "30")
    assert result["as_of"] == NOW
    assert result["agent"] == "lead"
    assert set(result["channels"]) == {"feishu", "weixin", "openai_api"}
    assert result["total"] == {
        "sessions": 4, "messages": 14, "largest_session": 5,
        "idle": [{"days": 7, "sessions": 2, "messages": 7}, {"days": 30, "sessions": 1, "messages": 5}],
    }
    assert result["channels"]["weixin"]["idle"][0]["messages"] == 0
    filtered = get("--channel", "weixin", "--channel", "openai_api", "--channel", "weixin")
    assert filtered["total"]["messages"] == 7
    assert get("--channel", "qq")["total"]["sessions"] == 0
    table = run("--idle-days", "30")
    assert table.exit_code == 0 and "idle >30d" in table.output
    assert "PRIVATE" not in table.output and "999" not in table.output


def test_agent_scope_in_shared_database(install):
    seed(install, "", [("same", "qq", 2)])
    seed(install, "support", [("same", "qq", 7)])
    assert get("--agent", "lead")["total"]["messages"] == 2
    assert get("--agent", "support")["total"]["messages"] == 7
    assert get("--agent", "default")["total"]["messages"] == 2
    assert run("--agent", "unknown").exit_code == 1


def test_committed_wal_rows_only_and_no_transcript_access(install, monkeypatch):
    seed(install, "", [("one", "qq", 1)])
    connect = sqlite3.connect
    reads = set()

    def read_only(path, **options):
        assert path.endswith("?mode=ro") and options["uri"]
        db = connect(path, **options)

        def authorize(action, table, column, *_):
            if action == sqlite3.SQLITE_READ:
                reads.add((table, column))
                if column in {"title", "content", "extras", "context_usage"}:
                    return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(authorize)
        return db

    with closing(connect(install)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("INSERT INTO messages(session_id, seq, role, content, created_at) VALUES ('one',2,'user','PRIVATE',1)")
        writer.commit()
        writer.execute("DELETE FROM messages")
        monkeypatch.setattr(history.sqlite3, "connect", read_only)
        assert get()["total"]["messages"] == 2
        assert ("sessions", "channel_type") in reads
        writer.rollback()
        assert writer.execute("SELECT count(*) FROM messages").fetchone()[0] == 2


@pytest.mark.parametrize("args", [
    ["--agent", " "], ["--channel", "task"], ["--channel", "unknown"], ["--idle-days", "0"],
    ["--idle-days", "-1"], ["--idle-days", "1.5"],
])
def test_invalid_filters(install, args):
    assert run(*args).exit_code == 2
    assert not install.parent.exists()


def test_missing_or_incompatible_store_is_not_initialized(install):
    assert run("--json").exit_code == 1
    assert not install.parent.exists()
    install.parent.mkdir(parents=True)
    with closing(sqlite3.connect(install)) as db:
        db.execute("CREATE TABLE sessions(session_id TEXT)")
    before = install.read_bytes()
    assert run().exit_code == 1
    assert install.read_bytes() == before
    install.write_bytes(b"PRIVATE broken db")
    failed = run()
    assert failed.exit_code == 1 and "PRIVATE" not in failed.output


def test_invalid_configuration_never_falls_back(install, tmp_path):
    seed(install, "", [("session", "qq", 1)])
    config = tmp_path / "config.json"
    workspace = json.loads(config.read_text(encoding="utf-8-sig"))["agent_workspace"]
    (Path(workspace) / "agents" / "team.json").write_text("[]")
    assert "team.json" in run().output
    config.write_text("broken")
    assert "config.json" in run().output


def test_history_help():
    result = run("--help")
    assert result.exit_code == 0 and "--idle-days" in result.output
    assert "history" in CliRunner().invoke(main, ["help"]).output


def test_invalid_activity_fails_without_returning_partial_counts(install):
    seed(install, "", [("a", "qq", 1), ("b", "weixin", 2)])
    with closing(sqlite3.connect(install)) as db, db:
        db.execute("UPDATE sessions SET last_active='malformed' WHERE session_id='b'")
    result = run("--idle-days", "30", "--json")
    assert result.exit_code == 1
    assert "Invalid last activity" in result.output and '"total"' not in result.output


def test_single_agent_install_with_no_roster(tmp_path, monkeypatch):
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text(json.dumps({"agent_workspace": str(tmp_path)}))
    seed(memory_index_db(base=tmp_path), "", [("a", "weixin", 1)])
    report = get()
    assert report["agent"] == "default" and report["total"]["messages"] == 1
    assert not (tmp_path / "agents").exists()
