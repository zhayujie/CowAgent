"""Single-document recovery from real evolution snapshots, without live undo."""
import json
import os

import pytest
from click.testing import CliRunner

from agent.evolution.backup import create_backup, create_backup_from_changes
from cli.cli import main
from cli.commands import skill_snapshots

OLD = b"before\n"


def invoke(*args):
    return CliRunner().invoke(main, ["skill", "snapshots", *map(str, args)])


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    ws = tmp_path / "agent"
    skill = ws / "skills/report/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(OLD)
    memory = ws / "MEMORY.md"
    memory.write_bytes(b"private note")
    key = create_backup(ws, [memory, skill])
    skill.write_bytes(b"after\n")
    memory.write_bytes(b"later memory")
    monkeypatch.setattr(skill_snapshots, "get_workspace_dir", lambda agent: ws)
    return ws, skill, key, ws / "memory/.evolution_backups" / key


def test_history_diff_and_copy_preserve_later_edits(snapshot, tmp_path):
    ws, skill, key, folder = snapshot
    listing = invoke("report")
    assert listing.exit_code == 0 and key in listing.output
    assert "different" in listing.output and "before\n" not in listing.output
    assert "private note" not in listing.output
    diff = invoke("report", "--backup", key, "--diff")
    assert diff.exit_code == 0 and "-before" in diff.output and "+after" in diff.output
    skill.unlink()
    skill.write_bytes(b"same name, new document")
    for _ in range(2):
        result = invoke("report", "--backup", key, "--export-to", tmp_path)
        assert result.exit_code == 0, result.output
    assert [p.read_bytes() for p in tmp_path.glob("report-*.txt")] == [OLD, OLD]
    assert skill.read_bytes() == b"same name, new document"
    assert (ws / "MEMORY.md").read_bytes() == b"later memory"
    assert (folder / "1.bak").read_bytes() == OLD


def test_missing_current_and_legacy_separators(snapshot, tmp_path):
    ws, skill, key, folder = snapshot
    manifest = folder / "manifest.json"
    data = json.loads(manifest.read_bytes())
    data[1]["rel"] = "skills\\report\\SKILL.md"
    manifest.write_text(json.dumps(data))
    skill.unlink()
    assert "missing" in invoke("report").output
    assert invoke("report", "--backup", key, "--export-to", tmp_path).exit_code == 0
    assert not skill.exists()


def test_created_only_never_removes_or_exports(snapshot, tmp_path):
    ws, skill, _, _ = snapshot
    key = create_backup_from_changes(ws, {skill: (None, skill.read_bytes())})
    assert "created, no earlier copy" in invoke("report", "--backup", key).output
    assert invoke("report", "--backup", key, "--export-to", tmp_path).exit_code != 0
    assert skill.read_bytes() == b"after\n" and not list(tmp_path.glob("*.txt"))


@pytest.mark.parametrize("bad", ["duplicate", "reuse", "outside", "missing", "invalid", "oversize"])
def test_unusable_snapshot(snapshot, tmp_path, bad):
    ws, skill, key, folder = snapshot
    manifest = folder / "manifest.json"
    data = json.loads(manifest.read_bytes())
    if bad == "duplicate":
        data.append(data[1])
    if bad == "reuse":
        data[1]["bak"] = "0.bak"
    if bad == "outside":
        data[1]["bak"] = "../../MEMORY.md"
    if bad == "missing":
        (folder / "1.bak").unlink()
    if bad == "oversize":
        (folder / "1.bak").write_bytes(b"a" * (4 * 1024 * 1024 + 1))
    manifest.write_text(json.dumps(data) if bad != "invalid" else "{")
    result = invoke("report", "--backup", key, "--export-to", tmp_path)
    assert result.exit_code != 0 and not list(tmp_path.glob("*.txt"))
    assert skill.read_bytes() == b"after\n"


def test_selection_and_destination(snapshot, tmp_path):
    ws, _, key, _ = snapshot
    assert invoke("report", "--export-to", tmp_path).exit_code != 0
    assert invoke("report", "--backup", key, "--export-to", ws).exit_code != 0
    assert invoke("report", "--backup", key, "--export-to", ws / "skills").exit_code != 0
    assert invoke("report", "--backup", "../x").exit_code != 0
    assert invoke("../report").exit_code != 0
    assert invoke("report", "--backup", key, "--diff", "--export-to", tmp_path).exit_code != 0


@pytest.mark.skipif(os.name == "nt", reason="symlink creation requires permissions")
@pytest.mark.parametrize("linked", ["memory", "payload", "current", "export"])
def test_links(snapshot, tmp_path, linked):
    ws, skill, key, folder = snapshot
    if linked == "export":
        dest = tmp_path / "linked"
        dest.symlink_to(ws)
        result = invoke("report", "--backup", key, "--export-to", dest)
    else:
        target = {"memory": ws / "memory", "payload": folder / "1.bak", "current": skill}[linked]
        real = target.rename(tmp_path / "other")
        target.symlink_to(real)
        result = invoke("report", "--backup", key, "--diff")
    assert result.exit_code != 0


def test_diff_prints_control_characters_as_text(snapshot):
    _, skill, key, _ = snapshot
    skill.write_bytes(b"line\x1b[31m")
    result = invoke("report", "--backup", key, "--diff")
    assert result.exit_code == 0 and "\x1b" not in result.output and "\\x1b" in result.output


def test_real_cli_resolution(tmp_path, monkeypatch):
    ws = tmp_path / "configured"
    skill = ws / "skills/report/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(OLD)
    key = create_backup(ws, [skill])
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text(json.dumps({"agent_workspace": str(ws)}))
    assert key in invoke("report").output
    assert invoke("report", "--agent", "unknown").exit_code != 0


def test_history_retains_valid_entry_next_to_broken_snapshot(snapshot):
    ws, skill, key, folder = snapshot
    broken = folder.parent / "20261020-123456-001"
    broken.mkdir()
    (broken / "manifest.json").write_text("{")
    result = invoke("report")
    assert result.exit_code == 0 and key in result.output and "unavailable" in result.output


def test_exact_bytes_even_when_diff_is_not_available(snapshot, tmp_path):
    _, _, key, folder = snapshot
    data = b"\xff\x00"
    (folder / "1.bak").write_bytes(data)
    assert invoke("report", "--backup", key, "--diff").exit_code != 0
    assert invoke("report", "--backup", key, "--export-to", tmp_path).exit_code == 0
    assert next(tmp_path.glob("report-*.txt")).read_bytes() == data
