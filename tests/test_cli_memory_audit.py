"""The local audit compares published source hashes without invoking sync."""
import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from agent.memory.config import MemoryConfig
from agent.memory.manager import MemoryManager
from cli.cli import main


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "cow #1"
    root.mkdir()
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"agent_workspace": str(root)}), encoding="utf-8")
    monkeypatch.setattr("common.state_dir.shared_root", lambda: root)
    monkeypatch.setattr("config.conf", lambda: {"knowledge": True})
    return root


def audit(*args, code=0):
    result = CliRunner().invoke(main, ["memory", "audit", "--json", *args])
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.output)


def sync(root):
    manager = MemoryManager(MemoryConfig(workspace_root=str(root)))
    manager.sync_files()
    return manager


def snapshot(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes())
            for p in root.rglob("*") if p.is_file()}


def test_compare_real_sync_then_reconcile(workspace):
    root = workspace
    (root / "memory/dreams").mkdir(parents=True)
    (root / "knowledge/notes").mkdir(parents=True)
    for key in ("MEMORY.md", "memory/old.md", "memory/dreams/night.md", "memory/.secret.md",
                "knowledge/index.md", "knowledge/log.md", "knowledge/notes/index.md",
                "knowledge/notes/page.MD"):
        (root / key).write_bytes(b"PRIVATE\r\n")
    (root / "memory/blank.md").write_bytes(b"  \n")
    manager = sync(root)
    manager.close()
    before = snapshot(root)
    assert audit()["current"] == 4
    assert snapshot(root) == before  # no migration, WAL sidecars, etc.

    note = root / "MEMORY.md"
    original = note.stat()
    note.write_bytes(b"CHANGED\r\n")
    os.utime(note, ns=(original.st_atime_ns, original.st_mtime_ns))
    (root / "memory/old.md").unlink()
    (root / "knowledge/new.md").write_bytes(b"PRIVATE")
    before = snapshot(root)
    report = audit(code=1)
    assert report["issues"] == [
        {"path": "MEMORY.md", "reason": "changed"},
        {"path": "knowledge/new.md", "reason": "unindexed"},
        {"path": "memory/old.md", "reason": "index_only"},
    ]
    assert report["current"] == 2
    assert "PRIVATE" not in str(report) and str(workspace) not in str(report)
    limited = audit("--limit", "1", code=1)
    assert limited["omitted"] == 2 and limited["issues"] == report["issues"][:1]
    assert limited["counts"] == report["counts"]
    assert snapshot(root) == before
    sync(root).close()
    assert audit()["current"] == 4


def test_live_wal_only_sees_committed_hashes(workspace):
    note = workspace / "MEMORY.md"
    note.write_bytes(b"old")
    manager = sync(workspace)
    try:
        note.write_bytes(b"new")
        db = manager.storage.conn
        db.execute("UPDATE files SET hash=?", (manager.storage.compute_hash("new"),))
        assert audit(code=1)["counts"] == {"changed": 1}
        db.commit()
        assert audit()["current"] == 1
    finally:
        manager.close()


def test_absent_index_and_invalid_text(workspace):
    (workspace / "MEMORY.md").write_bytes(b"unindexed")
    result = audit(code=1)
    assert result["index"] == "absent"
    assert result["counts"] == {"unindexed": 1}
    assert not (workspace / "memory").exists()
    (workspace / "MEMORY.md").write_bytes(b"\xff")
    assert audit(code=2)["counts"] == {"unreadable": 1}
    assert not (workspace / "memory").exists()


def test_shared_knowledge_agent_isolation_and_opt_out(workspace):
    root = workspace
    agent = root / "agents/research"
    agent.mkdir(parents=True)
    (root / "agents/team.json").write_text(json.dumps({
        "agents": [{"id": "default", "name": "Main"}, {"id": "research", "name": "Research"}]
    }), encoding="utf-8")
    (root / "knowledge").mkdir()
    (root / "knowledge/report.md").write_bytes(b"shared")
    (root / "MEMORY.md").write_bytes(b"main only")
    sync(agent).close()
    result = audit("--agent", "research")
    assert result["agent"] == "research" and result["knowledge"] == "shared"
    assert result["current"] == 1
    (root / "knowledge/report.md").unlink()
    (root / "knowledge").rmdir()
    assert audit("--agent", "research", code=2)["counts"] == {"unavailable": 1}
    (agent / "knowledge").mkdir()
    result = audit("--agent", "research", code=1)
    assert result["knowledge"] == "local"
    assert result["issues"] == [{"path": "knowledge/report.md", "reason": "index_only"}]
    assert "Unknown Agent" in audit("--agent", "missing", code=2)["error"]
    (root.parent / "config.json").write_text(
        json.dumps({"agent_workspace": str(root), "knowledge": False}), encoding="utf-8")
    assert audit("--agent", "research")["knowledge"] == "disabled"


def test_links_and_directory_errors_never_imply_deletion(workspace, monkeypatch):
    (workspace / "memory").mkdir()
    (workspace / "memory/note.md").write_bytes(b"old")
    sync(workspace).close()
    original = os.walk

    def denied(root, onerror):
        if Path(root).name == "memory":
            onerror(PermissionError())
            return
        yield from original(root, onerror=onerror)

    with monkeypatch.context() as patch:
        patch.setattr(os, "walk", denied)
        assert audit(code=2)["counts"] == {"unavailable": 1}
    note = workspace / "memory/note.md"
    note.unlink()
    try:
        note.symlink_to(workspace.parent / "config.json")
    except OSError:
        pytest.skip("symlinks unavailable")
    assert audit(code=2)["counts"] == {"skipped_link": 1}


def test_invalid_database_is_not_repaired(workspace):
    db = workspace / "memory/long-term/index.db"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"not an index")
    before = snapshot(workspace)
    assert "error" in audit(code=2)
    assert snapshot(workspace) == before


def test_human_output_includes_actions_without_content(workspace):
    (workspace / "MEMORY.md").write_bytes(b"PRIVATE")
    result = CliRunner().invoke(main, ["memory", "audit"])
    assert result.exit_code == 1
    assert "unindexed" in result.output and "MEMORY.md" in result.output
    assert "PRIVATE" not in result.output and "first sync" in result.output


@pytest.mark.parametrize("name", ["config", "team"])
def test_broken_settings_do_not_fall_back(workspace, name):
    path = workspace.parent / "config.json" if name == "config" else workspace / "agents/team.json"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"broken")
    assert "error" in audit(code=2)
    assert not (workspace / "memory").exists()


def test_staged_inputs_are_not_published_files(workspace):
    note = workspace / "MEMORY.md"
    note.write_bytes(b"initial")
    m = sync(workspace)
    try:
        note.write_bytes(b"replacement")
        m.storage.defer_embeddings("scope", 123456, {"stage": [0.1, 0.2]})
        assert audit(code=1)["counts"] == {"changed": 1}
        assert m.storage.pending_embeddings("scope", 0) is None
        assert list(m.storage.pending_embeddings("scope", 123457)) == ["stage"]
    finally:
        m.close()
