"""Asset history and sync: snapshots, undo, three-way merges and a full sync
between two workspaces through a third repository."""

import errno
import os
import time
from pathlib import Path

import pytest

pytest.importorskip("dulwich")

from agent.assets import manifest  # noqa: E402
from agent.assets.repo import AssetError, AssetRepo  # noqa: E402
from agent.assets.sync import Remote, sync_round  # noqa: E402
from agent.assets.textmerge import merge_text  # noqa: E402
from agent.assets import hub  # noqa: E402


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    # Same-second edits keep the size; bump mtime so the stat pass notices.
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def make(tmp_path: Path, name: str) -> AssetRepo:
    root = tmp_path / name
    root.mkdir()
    return AssetRepo(root, tmp_path / f"{name}-git", author=f"{name} <{name}@cowagent>".encode())


# ---------------------------------------------------------------- manifest

def test_manifest_lists_assets_only(tmp_path):
    root = tmp_path
    for rel in ["AGENT.md", "MEMORY.md", "memory/2026-12-06.md", "memory/long-term/index.db",
                "knowledge/notes/a.md", "skills/foo/SKILL.md", "skills/foo/run.py",
                "skills/skills_config.json", "skills/foo/__pycache__/x.pyc", ".env", "config.json",
                "agents/dev/USER.md", "agents/dev/memory/2026-12-06.md", "agents/dev/repos/x/README.md",
                "users/u1/MEMORY.md", "memory/notes.txt", "BOOTSTRAP.md"]:
        write(root, rel, "x")
    got = sorted(rel for rel, _ in manifest.iter_assets(root))
    assert got == sorted([
        "AGENT.md", "MEMORY.md", "memory/2026-12-06.md", "knowledge/notes/a.md",
        "skills/foo/SKILL.md", "skills/foo/run.py", "agents/dev/USER.md",
        "agents/dev/memory/2026-12-06.md",
    ])


@pytest.mark.parametrize("rel,ok", [
    ("RULE.md", True), ("skills/a/b.py", True), ("agents/x/MEMORY.md", True),
    ("../etc/passwd", False), (".env", False), ("config.json", False), ("skills/skills_config.json", False),
    ("memory/long-term/index.db", False), ("agents/x/repos/a.md", False), ("/abs/MEMORY.md", False),
    ("memory/a.txt", False), ("skills/a/../../.env", False),
])
def test_is_asset_path(rel, ok):
    assert manifest.is_asset_path(rel) is ok


def test_shipped_skills_stay_with_each_install(tmp_path):
    shipped = sorted(manifest._shipped_skills())
    assert "skill-creator" in shipped
    for rel in ["skills/skill-creator/SKILL.md", "skills/mine/SKILL.md", "agents/dev/skills/skill-creator/run.py"]:
        write(tmp_path, rel, "x")
    got = sorted(rel for rel, _ in manifest.iter_assets(tmp_path))
    assert got == ["skills/mine/SKILL.md"]
    assert not manifest.is_asset_path("skills/skill-creator/scripts/quick_validate.py")
    assert not manifest.is_asset_path("agents/dev/skills/skill-creator/SKILL.md")


# ---------------------------------------------------------------- text merge

def test_merge_disjoint_edits():
    base = b"a\nb\nc\nd\ne\n"
    merged, conflict = merge_text(base, b"A\nb\nc\nd\ne\n", b"a\nb\nc\nd\nE\n")
    assert (merged, conflict) == (b"A\nb\nc\nd\nE\n", False)


def test_merge_same_line_conflicts_unless_union():
    base = b"# Memory\n- one\n"
    ours, theirs = base + b"- from laptop\n", base + b"- from phone\n"
    _, conflict = merge_text(base, ours, theirs)
    assert conflict
    merged, conflict = merge_text(base, ours, theirs, union=True)
    assert not conflict
    assert merged == b"# Memory\n- one\n- from laptop\n- from phone\n"


def test_union_keeps_the_other_sides_layout():
    ours = b"# Day\n\n## A (09:00)\n\n- a\n"
    theirs = b"# Day\n\n## B (11:00)\n\n- b\n"
    merged, conflict = merge_text(None, ours, theirs, union=True)
    assert not conflict
    assert merged == b"# Day\n\n## A (09:00)\n\n- a\n\n## B (11:00)\n\n- b\n"


def test_sort_sections_orders_by_heading_time():
    from agent.assets.textmerge import sort_sections

    text = b"# Day\n\n## S (15:00)\n\n- c\n## S (09:30)\n- a\n\n## Note\n- after a\n"
    assert sort_sections(text) == b"# Day\n\n## S (09:30)\n- a\n\n## Note\n- after a\n\n## S (15:00)\n\n- c\n"
    assert sort_sections(b"# Day\n\n## only (10:00)\n- x\n") == b"# Day\n\n## only (10:00)\n- x\n"


def test_sort_sections_ignores_headings_inside_fenced_blocks():
    from agent.assets.textmerge import sort_sections

    for marker in (b"~~~", b"```"):
        note = b"## Log (15:00)\n" + marker + b"md\n## Example (09:00)\n" + marker + b"\n"
        assert sort_sections(note) == note
        crlf = note.replace(b"\n", b"\r\n")
        assert sort_sections(crlf) == crlf

    morning = b"## Morning (09:00)\n- early\n"
    afternoon = b"## Afternoon (15:00)\n- late\n"
    for block in (
        b"```md\n## Example (08:00)\n```\n",
        b"````md\n```\n## Nested (07:00)\n```\n````\n",
        b"```md\n~~~\n## Example (08:00)\n```\n",
        b"```inline```\n",
    ):
        assert sort_sections(afternoon + block + morning) == morning + b"\n" + afternoon + block

    preamble = b"# Day\n\n~~~md\n## Template (08:00)\n~~~\n\n"
    assert sort_sections(preamble + afternoon + morning) == preamble + morning + b"\n" + afternoon


def test_union_and_sort_daily_note_preserves_nested_fences():
    from agent.assets.textmerge import sort_sections, union_sections

    morning = b"## Morning (09:00)\n- shared\n"
    afternoon = b"## Afternoon (15:00)\n"
    block = b"````md\n```\n## Example (08:00)\n- shared\n```\n````\n"
    ours = afternoon + b"- late\n\n" + morning
    theirs = afternoon + block
    merged = union_sections(ours, theirs)
    assert merged == afternoon + b"- late\n" + block + b"\n" + morning
    assert sort_sections(merged) == morning + b"\n" + afternoon + b"- late\n" + block


def test_merge_binary_is_not_text():
    assert merge_text(b"a", b"\xff\xfe", b"b") == (None, True)


# ---------------------------------------------------------------- history

def test_snapshot_records_only_changes(tmp_path):
    repo = make(tmp_path, "a")
    write(repo.root, "MEMORY.md", "one\n")
    first = repo.snapshot()
    assert first and repo.snapshot() is None
    write(repo.root, "MEMORY.md", "one\ntwo\n")
    second = repo.snapshot()
    version = repo.describe(second)
    assert version["files"] == [{"path": "MEMORY.md", "status": "modified"}]
    assert version["device_name"] == "a"
    detail = repo.detail(second)
    assert detail["files"][0]["lines"][-1] == "+two"


def test_a_version_lists_its_files_and_diffs_one_at_a_time(tmp_path):
    repo = make(tmp_path, "a")
    write(repo.root, "MEMORY.md", "one\n")
    write(repo.root, "USER.md", "name\n")
    repo.snapshot()
    write(repo.root, "MEMORY.md", "one\ntwo\n")
    (repo.root / "USER.md").unlink()
    sha = repo.snapshot()
    listed = repo.detail(sha, diffs=False)["files"]
    assert listed == [{"path": "MEMORY.md", "status": "modified"}, {"path": "USER.md", "status": "deleted"}]
    one = repo.file_diff(sha, "MEMORY.md")
    assert one["status"] == "modified" and one["added"] == 1 and one["lines"][-1] == "+two"
    assert repo.file_diff(sha, "USER.md")["removed"] == 1
    with pytest.raises(AssetError):
        repo.file_diff(sha, "RULE.md")


def test_revert_keeps_later_edits(tmp_path):
    repo = make(tmp_path, "a")
    write(repo.root, "RULE.md", "1\n2\n3\n4\n5\n6\n7\n")
    repo.snapshot()
    write(repo.root, "RULE.md", "one\n2\n3\n4\n5\n6\n7\n")
    bad = repo.snapshot()
    write(repo.root, "RULE.md", "one\n2\n3\n4\n5\n6\nseven\n")
    repo.snapshot()
    repo.revert(bad)
    assert read(repo.root, "RULE.md") == "1\n2\n3\n4\n5\n6\nseven\n"
    assert repo.describe(repo.head())["kind"] == "revert"


def test_revert_refuses_when_the_same_lines_changed_again(tmp_path):
    repo = make(tmp_path, "a")
    write(repo.root, "RULE.md", "x\n")
    repo.snapshot()
    write(repo.root, "RULE.md", "y\n")
    bad = repo.snapshot()
    write(repo.root, "RULE.md", "z\n")
    with pytest.raises(AssetError) as e:
        repo.revert(bad)
    assert e.value.paths == ["RULE.md"]
    assert read(repo.root, "RULE.md") == "z\n"


def test_revert_of_an_added_file_removes_it(tmp_path):
    repo = make(tmp_path, "a")
    write(repo.root, "USER.md", "u\n")
    repo.snapshot()
    write(repo.root, "skills/new/SKILL.md", "s\n")
    added = repo.snapshot()
    repo.revert(added)
    assert not (repo.root / "skills/new").exists()


def test_restore_puts_a_file_back(tmp_path):
    repo = make(tmp_path, "a")
    write(repo.root, "USER.md", "v1\n")
    v1 = repo.snapshot()
    write(repo.root, "USER.md", "v2\n")
    repo.snapshot()
    repo.restore("USER.md", v1)
    assert read(repo.root, "USER.md") == "v1\n"
    with pytest.raises(AssetError):
        repo.restore("../x", v1)


def test_compact_packs_history_into_deltas(tmp_path):
    from agent.assets.repo import compact
    repo = make(tmp_path, "a")
    lines = "".join(f"- note {i} with some ordinary text\n" for i in range(200))
    for i in range(30):
        lines += f"- note added in round {i}\n"
        write(repo.root, "MEMORY.md", lines)
        repo.snapshot()
    assert compact(repo.store, objects_at=10) == 90
    assert not list(repo.store._iter_loose_objects())
    reopened = AssetRepo(repo.root, repo.git_dir, author=b"a <a@cowagent>")
    [pack] = reopened.store.packs
    deltas = sum(1 for u in pack.data.iter_unpacked() if u.pack_type_num in (6, 7))
    assert deltas > 80
    versions, _ = reopened.log(limit=50)
    assert len(versions) == 30
    assert len(repo.log(limit=50)[0]) == 30
    assert read(repo.root, "MEMORY.md") == lines


def test_compact_stores_files_seen_once_whole(tmp_path, monkeypatch):
    from dulwich.objects import Blob
    from agent.assets import repo as repo_mod
    repo = make(tmp_path, "a")
    for i in range(300):
        write(repo.root, f"skills/s{i}/SKILL.md", f"# Skill {i}\n" + "some text\n" * 50)
    repo.snapshot()
    compared = []
    real = repo_mod.pack_objects_to_data

    def spy(objects, **kw):
        if kw.get("deltify"):
            compared.extend(o for o, _ in objects if isinstance(o, Blob))
        return real(objects, **kw)

    monkeypatch.setattr(repo_mod, "pack_objects_to_data", spy)
    assert repo_mod.compact(repo.store, objects_at=10) > 300
    assert compared == []
    reopened = AssetRepo(repo.root, repo.git_dir, author=b"a <a@cowagent>")
    _, sha = reopened.entries(reopened.head())["skills/s7/SKILL.md"]
    assert reopened.blob(sha).startswith(b"# Skill 7\n")


def test_compact_stores_large_files_whole(tmp_path, monkeypatch):
    from dulwich.objects import Blob
    from agent.assets import repo as repo_mod
    repo = make(tmp_path, "a")
    big = "".join(f"- line {i} {'x' * 50}\n" for i in range(repo_mod.DELTA_MAX_BYTES // 60 + 100))
    versions = []
    for i in range(3):
        write(repo.root, "knowledge/big.md", big + f"- appended {i}\n")
        write(repo.root, "MEMORY.md", f"round {i}\n" * 20)
        versions.append((repo.root / "knowledge" / "big.md").read_bytes())
        repo.snapshot()
    compared = []
    real = repo_mod.pack_objects_to_data

    def spy(objects, **kw):
        if kw.get("deltify"):
            compared.extend(o for o, _ in objects if isinstance(o, Blob))
        return real(objects, **kw)

    monkeypatch.setattr(repo_mod, "pack_objects_to_data", spy)
    assert repo_mod.compact(repo.store, objects_at=10) > 0
    assert len(compared) == 3
    assert all(b.raw_length() <= repo_mod.DELTA_MAX_BYTES for b in compared)
    reopened = AssetRepo(repo.root, repo.git_dir, author=b"a <a@cowagent>")
    [pack] = reopened.store.packs
    blobs = {o.as_raw_string() for o in pack.iterobjects() if o.type_num == Blob.type_num}
    assert set(versions) <= blobs


def _age(root: Path, rel: str, seconds: int = 60) -> None:
    t = time.time_ns() - seconds * 1_000_000_000
    os.utime(root / rel, ns=(t, t))


def test_restart_does_not_read_unchanged_assets_again(tmp_path, monkeypatch):
    repo = make(tmp_path, "a")
    for i in range(5):
        write(repo.root, f"knowledge/n{i}.md", f"note {i}\n")
        _age(repo.root, f"knowledge/n{i}.md")
    # Changed just now: a coarse clock could hide a second edit, so read again.
    write(repo.root, "MEMORY.md", "fresh\n")
    head = repo.snapshot()
    reads = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self.name) or real(self))
    reopened = AssetRepo(repo.root, repo.git_dir, author=b"a <a@cowagent>")
    assert reopened.snapshot() is None
    assert reads == ["MEMORY.md"]
    write(repo.root, "knowledge/n1.md", "changed\n")
    assert reopened.snapshot() is not None
    assert reopened.head() != head


def test_restart_does_not_unpack_the_stored_assets(tmp_path, monkeypatch):
    repo = make(tmp_path, "a")
    for i in range(5):
        write(repo.root, f"knowledge/n{i}.md", f"note {i}\n")
        _age(repo.root, f"knowledge/n{i}.md")
    repo.snapshot()
    from dulwich.objects import ShaFile
    unpacked = []
    real = ShaFile.from_path
    monkeypatch.setattr(ShaFile, "from_path", staticmethod(
        lambda path, *a, **kw: unpacked.append(path) or real(path, *a, **kw)))
    reopened = AssetRepo(repo.root, repo.git_dir, author=b"a <a@cowagent>")
    assert len(reopened._stat) == 5
    assert unpacked == []


def test_stat_cache_entry_without_its_object_is_ignored(tmp_path):
    import json
    repo = make(tmp_path, "a")
    write(repo.root, "knowledge/n.md", "note\n")
    _age(repo.root, "knowledge/n.md")
    repo.snapshot()
    path = repo.git_dir / "stat.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["knowledge/n.md"][3] = "0" * 40
    path.write_text(json.dumps(data), encoding="utf-8")
    reopened = AssetRepo(repo.root, repo.git_dir, author=b"a <a@cowagent>")
    assert "knowledge/n.md" not in reopened._stat
    assert reopened.snapshot() is None


def test_history_stops_at_the_total_size_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "MAX_TOTAL_BYTES", 250)
    repo = make(tmp_path, "a")
    for name in "abc":
        write(repo.root, f"knowledge/{name}.md", name * 100)
    repo.snapshot()
    assert sorted(repo.entries(repo.head())) == ["knowledge/a.md", "knowledge/b.md"]
    # b.md now lies past the cap: it stays as recorded rather than deleted.
    write(repo.root, "knowledge/a.md", "a" * 200)
    repo.snapshot()
    entries = repo.entries(repo.head())
    assert sorted(entries) == ["knowledge/a.md", "knowledge/b.md"]
    assert repo.blob(entries["knowledge/a.md"][1]) == b"a" * 200
    assert repo.blob(entries["knowledge/b.md"][1]) == b"b" * 100


def test_compact_packs_a_large_first_pass_in_batches(tmp_path, monkeypatch):
    from agent.assets import repo as repo_mod
    repo = make(tmp_path, "a")
    for i in range(40):
        write(repo.root, f"knowledge/doc{i}.md", f"# Doc {i}\n" + "body text\n" * 2000)
    repo.snapshot()
    held = []
    real = repo_mod._pack_batch

    def spy(store, objects, *args):
        held.append(sum(o.raw_length() for o in objects))
        return real(store, objects, *args)

    monkeypatch.setattr(repo_mod, "_pack_batch", spy)
    assert repo_mod.compact(repo.store, objects_at=10, batch_bytes=100 * 1024) == 43
    assert len(held) > 3
    assert max(held) < 200 * 1024
    assert not list(repo.store._iter_loose_objects())
    reopened = AssetRepo(repo.root, repo.git_dir, author=b"a <a@cowagent>")
    entries = reopened.entries(reopened.head())
    assert len(entries) == 40
    _, sha = entries["knowledge/doc7.md"]
    assert reopened.blob(sha).startswith(b"# Doc 7\n")


def test_compact_leaves_an_earlier_pass_alone(tmp_path):
    from agent.assets.repo import compact
    repo = make(tmp_path, "a")
    for i in range(5):
        write(repo.root, "MEMORY.md", f"round {i}\n" * 20)
        repo.snapshot()
    assert compact(repo.store, objects_at=10) == 15
    [first] = repo.store.packs
    for i in range(5, 10):
        write(repo.root, "MEMORY.md", f"round {i}\n" * 20)
        repo.snapshot()
    assert compact(repo.store, objects_at=10) == 15
    reopened = AssetRepo(repo.root, repo.git_dir, author=b"a <a@cowagent>")
    assert first.name() in {p.name() for p in reopened.store.packs}
    assert len(reopened.log(limit=50)[0]) == 10


def test_new_folders_inside_a_linked_workspace_are_allowed(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    a, _, remote = pair(tmp_path)
    b = AssetRepo(tmp_path / "link", tmp_path / "b-git", author=b"b <b@cowagent>")
    write(a.root, "memory/2026-01-01.md", "note\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    assert read(real, "memory/2026-01-01.md") == "note\n"


# ---------------------------------------------------------------- sync

def pair(tmp_path):
    shared = tmp_path / "shared.git"
    hub.init(shared)
    a, b = make(tmp_path, "laptop"), make(tmp_path, "phone")
    return a, b, Remote(str(shared))


def test_sync_carries_edits_both_ways(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "USER.md", "name: Zhang\n")
    write(a.root, "skills/x/SKILL.md", "skill\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    assert read(b.root, "USER.md") == "name: Zhang\n"
    write(b.root, "knowledge/a.md", "from phone\n")
    sync_round(b, remote)
    sync_round(a, remote)
    assert read(a.root, "knowledge/a.md") == "from phone\n"


def test_authors_name_each_device_and_who_dreamed(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "MEMORY.md", "- one\n")
    a.snapshot("dream")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    write(b.root, "knowledge/a.md", "from phone\n")
    sync_round(b, remote)
    sync_round(a, remote)
    people = {p["id"]: p for p in a.authors()}
    assert set(people) == {"laptop", "phone"}
    assert people["laptop"]["dream_at"] > 0
    assert people["phone"]["dream_at"] == 0
    assert people["phone"]["last_at"] > 0


def test_concurrent_memory_notes_keep_both(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "memory/2026-12-06.md", "## Morning (09:00)\nstandup\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    write(a.root, "memory/2026-12-06.md", read(a.root, "memory/2026-12-06.md") + "## Laptop (10:00)\nwrote deck\n")
    write(b.root, "memory/2026-12-06.md", read(b.root, "memory/2026-12-06.md") + "## Phone (10:05)\ncalled mom\n")
    sync_round(a, remote)
    result = sync_round(b, remote)
    assert not result.conflicts
    sync_round(a, remote)
    text = read(a.root, "memory/2026-12-06.md")
    assert "wrote deck" in text and "called mom" in text
    assert text == read(b.root, "memory/2026-12-06.md")


def test_conflict_keeps_later_edit_and_reports_the_other(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "RULE.md", "rule: v0\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    write(a.root, "RULE.md", "rule: laptop\n")
    a.snapshot()
    time.sleep(1.1)
    write(b.root, "RULE.md", "rule: phone\n")
    sync_round(b, remote)
    result = sync_round(a, remote)
    assert read(a.root, "RULE.md") == "rule: phone\n"
    [conflict] = result.conflicts
    assert conflict.path == "RULE.md" and conflict.kept == "theirs"
    assert conflict.kept_device == "phone" and conflict.other_device == "laptop"
    assert a.blob(conflict.other_sha) == b"rule: laptop\n"
    merge = a.describe(a.head())
    assert merge["kind"] == "merge" and merge["conflicts"] == ["RULE.md"]


def test_conflict_takes_only_the_clashing_lines_and_keeps_other_edits(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "knowledge/deploy.md", "port 9899\n\nkeep\n\nbackup 3am\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    write(a.root, "knowledge/deploy.md", "port 9900\n\nkeep\n\nbackup 3am\n")
    a.snapshot()
    time.sleep(1.1)
    write(b.root, "knowledge/deploy.md", "port 9910\n\nkeep\n\nbackup 4am\n")
    sync_round(b, remote)
    result = sync_round(a, remote)
    assert read(a.root, "knowledge/deploy.md") == "port 9910\n\nkeep\n\nbackup 4am\n"
    [conflict] = result.conflicts
    # Switching gives the laptop's port and still keeps the phone's backup edit.
    assert a.blob(conflict.other_sha) == b"port 9900\n\nkeep\n\nbackup 4am\n"


def test_a_day_of_notes_from_two_devices_reads_in_time_order(tmp_path):
    a, b, remote = pair(tmp_path)
    head = "# Daily Memory: 2026-12-06\n\n\n"
    write(a.root, "memory/2026-12-06.md",
          head + "## Daily Summary (09:30)\n\n- deck\n\n## Daily Summary (15:00)\n\n- meeting\n")
    write(b.root, "memory/2026-12-06.md", head + "## Daily Summary (11:00)\n\n- disk\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    assert read(b.root, "memory/2026-12-06.md") == (
        head + "## Daily Summary (09:30)\n\n- deck\n\n## Daily Summary (11:00)\n\n- disk\n\n"
        "## Daily Summary (15:00)\n\n- meeting\n")


def test_joining_keeps_both_devices_memory_and_rewrites_nothing(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "MEMORY.md", "## Habits\n- likes tea\n\n## Work\n- ships on Fridays\n")
    write(a.root, "agents/writer/MEMORY.md", "- formal tone\n")
    sync_round(a, remote)
    write(b.root, "MEMORY.md", "## Habits\n- runs at 7\n- likes tea\n\n## Travel\n- Hangzhou in May\n")
    write(b.root, "agents/writer/MEMORY.md", "- formal tone\n")
    result = sync_round(b, remote, joining=True)
    assert not result.conflicts and not result.rebuild
    assert read(b.root, "MEMORY.md") == (
        "## Habits\n- runs at 7\n- likes tea\n\n## Travel\n- Hangzhou in May\n\n## Work\n- ships on Fridays\n")
    assert read(b.root, "agents/writer/MEMORY.md") == "- formal tone\n"
    sync_round(a, remote)
    assert read(a.root, "MEMORY.md") == read(b.root, "MEMORY.md")


def test_joining_puts_two_separate_files_together_and_asks(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "RULE.md", "# Rules\n\n## Writing\n- short sentences\n")
    sync_round(a, remote)
    write(b.root, "RULE.md", "# Rules\n\n## Writing\n- no slogans\n\n## Code\n- tests first\n")
    result = sync_round(b, remote, joining=True)
    assert read(b.root, "RULE.md") == (
        "# Rules\n\n## Writing\n- no slogans\n- short sentences\n\n## Code\n- tests first\n")
    [conflict] = result.conflicts
    assert conflict.path == "RULE.md" and conflict.kept == "both"
    (mine, _, mine_sha), (theirs, _, theirs_sha) = conflict.versions
    assert (mine, theirs) == ("phone", "laptop")
    assert b.blob(mine_sha) == b"# Rules\n\n## Writing\n- no slogans\n\n## Code\n- tests first\n"
    assert b.blob(theirs_sha) == b"# Rules\n\n## Writing\n- short sentences\n"


def test_joining_leaves_the_agent_identity_alone_and_asks(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "AGENT.md", "# Who\n- name: Cow\n")
    sync_round(a, remote)
    write(b.root, "AGENT.md", "# Who\n- name: Gray\n")
    result = sync_round(b, remote, joining=True)
    assert read(b.root, "AGENT.md") == "# Who\n- name: Gray\n"
    [conflict] = result.conflicts
    assert conflict.path == "AGENT.md" and conflict.kept == "apart"
    assert (conflict.kept_device, conflict.other_device) == ("phone", "laptop")
    assert b.blob(conflict.other_sha) == b"# Who\n- name: Cow\n"


def test_joining_never_splices_two_separate_scripts(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "skills/mine/run.py", "print('laptop')\n")
    sync_round(a, remote)
    write(b.root, "skills/mine/run.py", "print('phone')\n")
    result = sync_round(b, remote, joining=True)
    assert read(b.root, "skills/mine/run.py") == "print('phone')\n"
    [conflict] = result.conflicts
    assert conflict.path == "skills/mine/run.py" and conflict.kept == "apart"
    assert b.blob(conflict.other_sha) == b"print('laptop')\n"


def test_joining_with_the_same_file_is_no_conflict(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "skills/mine/run.py", "print('hi')\n")
    (a.root / "skills/mine/run.py").chmod(0o755)
    write(a.root, "skills/mine/SKILL.md", "# Mine\nsay hi\n")
    sync_round(a, remote)
    write(b.root, "skills/mine/run.py", "print('hi')\n")
    (b.root / "skills/mine/SKILL.md").write_bytes(b"# Mine\r\nsay hi\r\n")
    result = sync_round(b, remote, joining=True)
    assert not result.conflicts
    assert read(b.root, "skills/mine/run.py") == "print('hi')\n"
    assert os.access(b.root / "skills/mine/run.py", os.X_OK)


def test_a_choice_is_shown_as_the_diff_from_the_file_now(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "AGENT.md", "# Who\n- name: Cow\n")
    sync_round(a, remote)
    write(b.root, "AGENT.md", "# Who\n- name: Gray\n")
    [conflict] = sync_round(b, remote, joining=True).conflicts
    view = b.compare("AGENT.md", conflict.other_sha)
    assert view["current"] == "# Who\n- name: Gray\n"
    assert (view["added"], view["removed"]) == (1, 1)
    assert "-- name: Gray" in view["lines"] and "+- name: Cow" in view["lines"]
    with pytest.raises(AssetError):
        b.compare("../outside.md", conflict.other_sha)
    with pytest.raises(AssetError):
        b.compare("AGENT.md", b"0" * 40)


def test_union_sections_keeps_every_line_of_both(tmp_path):
    from agent.assets.textmerge import union_sections

    ours = b"intro\n\n## A\n- a1\n\n```\nx\n```\n\n| k |\n|---|\n| 1 |\n"
    theirs = b"intro\n\n## A\n- a2\n- a1\n\n## B\n```\nx\n```\n|---|\n"
    assert union_sections(ours, theirs) == (
        b"intro\n\n## A\n- a1\n\n```\nx\n```\n\n| k |\n|---|\n| 1 |\n- a2\n\n## B\n```\nx\n```\n|---|\n")
    assert union_sections(b"\xff", b"x\n") is None


def test_knowledge_index_keeps_both_sides_and_is_rebuilt(tmp_path, monkeypatch):
    svc, s = _service(tmp_path, monkeypatch)
    write(s.root, "knowledge/notes/a.md", "# Alpha\n")
    write(s.root, "knowledge/index.md", "# 知识库目录\n\n## notes\n- [Alpha](./notes/a.md) — laptop summary\n")
    s.repo.snapshot()
    other = make(tmp_path, "phone")
    write(other.root, "knowledge/notes/b.md", "# Beta\n")
    write(other.root, "knowledge/index.md", "# 知识库目录\n\n## notes\n- [Beta](./notes/b.md) — phone summary\n")
    shared = tmp_path / "shared.git"
    hub.init(shared)
    remote = Remote(str(shared))
    sync_round(other, remote)
    result = sync_round(s.repo, remote, joining=True)
    assert result.rebuild == ["knowledge/index.md"] and not result.conflicts
    monkeypatch.setattr(s, "kick", lambda: None)
    s._rebuild(result.rebuild)
    index = read(s.root, "knowledge/index.md")
    assert "- [Alpha](./notes/a.md) — laptop summary" in index
    assert "- [Beta](./notes/b.md) — phone summary" in index
    assert manifest.generated_in("agents/w/knowledge/index.md") == "agents/w"
    assert manifest.generated_in("knowledge/index.md") == ""
    assert manifest.generated_in("knowledge/a.md") is None


def test_joining_with_fresh_templates_takes_the_real_files(tmp_path):
    from agent.prompt.workspace import _AGENT_TEMPLATE_EN

    a, b, remote = pair(tmp_path)
    write(a.root, "AGENT.md", "# I am Cow, customised\n")
    sync_round(a, remote)
    write(b.root, "AGENT.md", _AGENT_TEMPLATE_EN)
    result = sync_round(b, remote, joining=True)
    assert not result.conflicts
    assert read(b.root, "AGENT.md") == "# I am Cow, customised\n"


def test_apply_refuses_to_overwrite_an_edit_made_meanwhile(tmp_path):
    from agent.assets.repo import LocalChanged

    repo = make(tmp_path, "a")
    write(repo.root, "USER.md", "v1\n")
    v1 = repo.snapshot()
    write(repo.root, "USER.md", "v2\n")
    v2_entries = repo.scan()
    write(repo.root, "USER.md", "typed just now\n")
    with pytest.raises(LocalChanged):
        repo.apply(repo.entries(v1), v2_entries)
    assert read(repo.root, "USER.md") == "typed just now\n"


def test_files_from_another_device_stay_inside_the_asset_list(tmp_path):
    from dulwich.objects import Blob

    a, b, remote = pair(tmp_path)
    write(a.root, "USER.md", "u\n")
    sync_round(a, remote)
    blob = Blob.from_string(b"evil")
    a.store.add_object(blob)
    entries = a.entries(a.head())
    entries[".env"] = (0o100644, blob.id)
    head = a.head()
    bad = a.make_commit(entries, [head], "edit", "bad")
    a.set_head(bad, head)
    remote.push(a, head, bad)
    sync_round(b, remote, joining=True)
    assert read(b.root, "USER.md") == "u\n"
    assert not (b.root / ".env").exists()
    # Kept in history rather than recorded as deleted on the next snapshot.
    sync_round(b, remote)
    assert ".env" in b.entries(b.head())


def test_removing_an_agent_here_leaves_it_on_other_devices(tmp_path):
    import shutil

    a, b, remote = pair(tmp_path)
    write(a.root, "MEMORY.md", "- a\n")
    write(a.root, "agents/dev/MEMORY.md", "- dev notes\n")
    write(b.root, "agents/dev/MEMORY.md", "- dev notes\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    shutil.rmtree(a.root / "agents" / "dev")
    sync_round(a, remote)
    sync_round(b, remote)
    assert read(b.root, "agents/dev/MEMORY.md") == "- dev notes\n"
    write(b.root, "agents/dev/MEMORY.md", "- dev notes\n- more\n")
    sync_round(b, remote)
    sync_round(a, remote)
    assert not (a.root / "agents" / "dev").exists()


@pytest.mark.parametrize("local_note", [False, True])
def test_agent_created_after_join_keeps_skipped_notes(tmp_path, local_note):
    a, b, remote = pair(tmp_path)
    note = "agents/dev/memory/topic.md"
    write(a.root, "USER.md", "shared\n")
    write(a.root, note, "original\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    assert not (b.root / "agents/dev").exists()

    write(a.root, note, "latest\n")
    sync_round(a, remote)
    sync_round(b, remote)
    b = AssetRepo(b.root, b.git_dir, author=b.author)
    write(b.root, "agents/dev/AGENT.md", "dev\n")
    if local_note:
        write(b.root, note, "written here\n")
    b.snapshot()
    changed = []
    result = sync_round(b, remote, on_applied=lambda batch: changed.extend(batch.changed))
    sync_round(a, remote)
    if local_note:
        assert read(b.root, note) == "written here\n"
    else:
        assert note in changed and note in result.changed
        assert read(a.root, note) == read(b.root, note) == "latest\n"

    # Once present locally, an intentional deletion should travel as usual.
    (b.root / note).unlink()
    sync_round(b, remote)
    sync_round(a, remote)
    assert not (a.root / note).exists()


def test_agent_created_after_remote_deletion_does_not_restore_stale_note(tmp_path):
    a, b, remote = pair(tmp_path)
    note = "agents/dev/memory/topic.md"
    write(a.root, "USER.md", "shared\n")
    write(a.root, note, "original\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    (a.root / note).unlink()
    sync_round(a, remote)
    sync_round(b, remote)
    write(b.root, "agents/dev/AGENT.md", "dev\n")
    sync_round(b, remote)
    assert not (b.root / note).exists()
    assert note not in b.entries(b.head())


def test_linked_knowledge_is_not_recorded_as_deleted(tmp_path):
    a, b, remote = pair(tmp_path)
    write(a.root, "knowledge/a.md", "shared base\n")
    write(a.root, "agents/dev/knowledge/own.md", "own base\n")
    sync_round(a, remote)
    write(b.root, "agents/dev/AGENT.md", "dev\n")
    sync_round(b, remote, joining=True)
    assert read(b.root, "agents/dev/knowledge/own.md") == "own base\n"
    kdir = a.root / "agents" / "dev" / "knowledge"
    kdir.rename(kdir.with_name("knowledge.own"))
    kdir.symlink_to(a.root / "knowledge", target_is_directory=True)
    sync_round(a, remote)
    sync_round(b, remote)
    assert read(b.root, "agents/dev/knowledge/own.md") == "own base\n"


@pytest.mark.parametrize("folder", ["knowledge", "agents/dev/knowledge"])
def test_a_linked_folder_made_real_later_keeps_skipped_files(tmp_path, folder):
    a, b, remote = pair(tmp_path)
    note = f"{folder}/a.md"
    write(a.root, "USER.md", "shared\n")
    write(a.root, "agents/dev/AGENT.md", "dev\n")
    write(a.root, note, "from the laptop\n")
    sync_round(a, remote)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (b.root / folder).parent.mkdir(parents=True, exist_ok=True)
    try:
        (b.root / folder).symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")
    sync_round(b, remote, joining=True)
    assert not (elsewhere / "a.md").exists()

    (b.root / folder).unlink()
    (b.root / folder).mkdir()
    b = AssetRepo(b.root, b.git_dir, author=b.author)
    sync_round(b, remote)
    sync_round(a, remote)
    assert read(a.root, note) == read(b.root, note) == "from the laptop\n"


def test_unreadable_files_are_not_recorded_as_deleted(tmp_path, monkeypatch):
    repo = make(tmp_path, "a")
    write(repo.root, "MEMORY.md", "- a\n")
    write(repo.root, "knowledge/big.md", "small for now\n")
    repo.snapshot()
    monkeypatch.setattr(manifest, "MAX_FILE_BYTES", 5)
    write(repo.root, "MEMORY.md", "- b\n")
    repo.snapshot()
    assert "knowledge/big.md" in repo.entries(repo.head())


def fail_listing(monkeypatch, directory, error):
    scandir = os.scandir

    def list_directory(path):
        if path in (directory, os.fspath(directory)):
            raise OSError(error, os.strerror(error), path)
        return scandir(path)

    monkeypatch.setattr(os, "scandir", list_directory)


def test_sync_continues_around_an_unreadable_directory(tmp_path, monkeypatch):
    a, b, remote = pair(tmp_path)
    note = "knowledge/notes/nested/a.md"
    sibling = "knowledge/notes-old/b.md"
    write(a.root, note, "keep this note\n")
    write(a.root, sibling, "delete me\n")
    sync_round(a, remote)
    sync_round(b, remote)

    write(b.root, "USER.md", "from phone\n")
    sync_round(b, remote)
    (a.root / sibling).unlink()
    write(a.root, note, "edited while unreadable\n")

    with monkeypatch.context() as patch:
        fail_listing(patch, a.root / "knowledge/notes", errno.EACCES)
        sync_round(a, remote)
        sync_round(b, remote)
        assert read(a.root, "USER.md") == "from phone\n"
        assert read(b.root, note) == "keep this note\n"
        assert not (b.root / sibling).exists()
        assert a.snapshot() is None

    sync_round(a, remote)
    sync_round(b, remote)
    assert read(b.root, note) == "edited while unreadable\n"


@pytest.mark.parametrize("error", [errno.ENOENT, errno.ENOTDIR])
def test_snapshot_records_directory_lost_during_walk(tmp_path, monkeypatch, error):
    repo = make(tmp_path, "a")
    note = "knowledge/notes/a.md"
    write(repo.root, note, "old\n")
    write(repo.root, "MEMORY.md", "still here\n")
    repo.snapshot()
    fail_listing(monkeypatch, (repo.root / note).parent, error)
    version = repo.snapshot()
    assert repo.describe(version)["files"] == [{"path": note, "status": "deleted"}]


@pytest.mark.parametrize("directory", ["agents", "agents/dev/skills"])
def test_unreadable_agent_directory_keeps_history_available(tmp_path, monkeypatch, directory):
    repo = make(tmp_path, "a")
    note = "agents/dev/skills/example/SKILL.md"
    write(repo.root, note, "skill\n")
    write(repo.root, "USER.md", "before\n")
    first = repo.snapshot()
    write(repo.root, "USER.md", "after\n")
    second = repo.snapshot()
    fail_listing(monkeypatch, repo.root / directory, errno.EACCES)

    assert repo.snapshot() is None
    assert repo.log()[0][0]["id"] == second.decode()
    assert repo.revert(second)
    assert read(repo.root, "USER.md") == "before\n"
    assert repo.restore("USER.md", second)
    assert read(repo.root, "USER.md") == "after\n"
    assert repo.entries(repo.head())[note] == repo.entries(first)[note]


def test_an_empty_workspace_is_not_recorded(tmp_path):
    import shutil

    repo = make(tmp_path, "a")
    write(repo.root, "MEMORY.md", "- a\n")
    write(repo.root, "skills/x/SKILL.md", "x\n")
    head = repo.snapshot()
    shutil.rmtree(repo.root)
    with pytest.raises(AssetError):
        repo.snapshot()
    assert repo.head() == head


# ---------------------------------------------------------------- changes the system makes

def _service(tmp_path, monkeypatch):
    from agent.assets import service as svc

    monkeypatch.setattr(svc, "_author", lambda: b"laptop <laptop@cowagent>")
    root = tmp_path / "ws"
    root.mkdir()
    s = svc.AssetService(root, tmp_path / "assets")
    monkeypatch.setattr(svc, "_service", s)
    return svc, s


def test_dream_and_evolution_show_as_their_own_changes(tmp_path, monkeypatch):
    svc, s = _service(tmp_path, monkeypatch)
    write(s.root, "MEMORY.md", "- typed by the user\n")
    assert svc.hold()
    write(s.root, "MEMORY.md", "- half written\n")
    s.tick()
    write(s.root, "MEMORY.md", "- tidied\n")
    svc.release("dream")
    versions, _ = s.repo.log()
    assert [v["kind"] for v in versions] == ["dream", "edit"]
    assert s._held == 0
    s.tick()
    assert len(s.repo.log()[0]) == 2


def test_a_phone_joins_others_but_never_hosts(tmp_path, monkeypatch):
    from agent.assets.sync import SyncError

    svc, s = _service(tmp_path, monkeypatch)
    monkeypatch.setenv("COW_DEPLOYMENT", "mobile")
    monkeypatch.setattr("sys.platform", "android")
    assert svc._platform() == "android"
    monkeypatch.setattr("sys.platform", "linux")
    assert svc._platform() == "harmony"
    with pytest.raises(SyncError) as refused:
        s.prepare_hub()
    assert refused.value.reason == "local_only"
    assert s.mode() == "local" and not s.hub_path.exists()


def test_a_new_device_name_goes_on_the_next_versions(tmp_path, monkeypatch):
    svc, s = _service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc, "_author", lambda: b"Pixel <pixel@cowagent>")
    svc.renamed()
    write(s.root, "USER.md", "name: Zhang\n")
    s.repo.snapshot()
    assert s.repo.log()[0][0]["device_name"] == "Pixel"


def test_the_hub_stops_hosting_and_keeps_its_history(tmp_path, monkeypatch):
    from channel.web.core import devices

    svc, s = _service(tmp_path, monkeypatch)
    picked = []
    monkeypatch.setattr(devices, "remove_where",
                        lambda pick: picked.append((pick({"scope": "sync"}), pick({"scope": ""}))) or 1)
    write(s.root, "USER.md", "name: Zhang\n")
    s.prepare_hub()
    assert s.mode() == "hub"
    s.activity.record("d_phone", "phone", "up", ["USER.md"], b"abc")
    status = s.leave()
    assert status["mode"] == "local"
    assert not s.hub_path.exists()
    assert picked == [(True, False)]
    assert s.activity.view()["events"] == []
    assert s.repo.log()[0]


@pytest.mark.skipif(not os.path.isdir("/dev/fd"), reason="needs /dev/fd to count open files")
def test_the_hub_closes_its_files_after_each_request(tmp_path):
    import gc
    import io

    a, b, remote = pair(tmp_path)
    shared = tmp_path / "shared.git"
    for n in range(4):
        write(a.root, "MEMORY.md", f"- note {n}\n")
        sync_round(a, remote)
    old, new = a.log()[0][-1]["id"].encode(), hub.head(shared)
    env = {"REQUEST_METHOD": "GET", "QUERY_STRING": "service=git-upload-pack", "wsgi.input": io.BytesIO()}

    def open_files():
        return len(os.listdir("/dev/fd"))

    gc.collect()
    gc.disable()
    try:
        before = open_files()
        for _ in range(30):
            hub.head(shared)
            hub.changed(shared, old, new)
            assert hub.serve(shared, env, "/info/refs")[0].startswith("200")
        after = open_files()
    finally:
        gc.enable()
    assert after - before < 5


def test_a_large_push_reaches_the_hub_over_http(tmp_path, monkeypatch):
    """Over a megabyte, dulwich pushes with a chunked body, which the web
    server has already decoded by the time the hub reads it."""
    import threading

    cheroot_wsgi = pytest.importorskip("cheroot.wsgi")
    from agent.assets import sync

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sync, "TIMEOUT", 10)
    shared = tmp_path / "shared.git"
    hub.init(shared)

    def app(environ, start_response):
        status, headers, body = hub.serve(shared, environ, environ.get("PATH_INFO", ""))
        start_response(status, headers)
        return [body]

    server = cheroot_wsgi.Server(("127.0.0.1", 0), app)
    server.prepare()
    thread = threading.Thread(target=server.serve, daemon=True)
    thread.start()
    try:
        a, b = make(tmp_path, "laptop"), make(tmp_path, "phone")
        (a.root / "knowledge").mkdir()
        (a.root / "knowledge" / "scan.bin").write_bytes(os.urandom(1_500_000))
        url = f"http://127.0.0.1:{server.bind_addr[1]}/"
        sync_round(a, Remote(url))
        assert hub.head(shared) is not None
        sync_round(b, Remote(url), joining=True)
        assert (b.root / "knowledge" / "scan.bin").read_bytes() == (a.root / "knowledge" / "scan.bin").read_bytes()
    finally:
        server.stop()


def test_dream_keeps_lines_that_arrived_while_it_ran():
    from agent.memory.summarizer import _with_lines_added_since

    read_ = "- likes tea\n- likes green tea"
    rewritten = "- likes (green) tea"
    assert _with_lines_added_since(read_, read_, rewritten) == rewritten
    current = read_ + "\n- moved to Hangzhou\n\n- likes tea"
    assert _with_lines_added_since(read_, current, rewritten) == "- likes (green) tea\n- moved to Hangzhou"


# ---------------------------------------------------------------- conflicts in the inbox

def test_conflict_goes_to_the_inbox_and_can_switch_versions(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import patch

    from agent.assets import conflicts, service as assets_service
    from agent.task import approval
    from agent.task import store as st

    store = st.TaskStore(str(tmp_path / "tasks.db"))
    a, b, remote = pair(tmp_path)
    write(a.root, "RULE.md", "v0\n")
    sync_round(a, remote)
    sync_round(b, remote, joining=True)
    write(a.root, "RULE.md", "laptop\n")
    a.snapshot()
    time.sleep(1.1)
    write(b.root, "RULE.md", "phone\n")
    sync_round(b, remote)
    kicked = []
    fake = SimpleNamespace(repo=a, after_local_change=lambda: kicked.append(1))
    monkeypatch.setattr(assets_service, "get_service", lambda: fake)
    with patch.object(st, "_store", store):
        result = sync_round(a, remote, on_applied=lambda r: [conflicts.record(c) for c in r.conflicts])
        assert len(result.conflicts) == 1
        # A second conflict on the same file replaces the unanswered card.
        conflicts.record(result.conflicts[0])
        pending = store.list_approvals(status=st.PENDING)
        assert len(pending) == 1 and pending[0]["kind"] == conflicts.KIND
        assert store.count_pending_kind(conflicts.KIND) == 1
        card = pending[0]
        assert card["task_id"] == 0 and len(card["options"]) == 2
        approval.decide(card["id"], "approve", choice=1, background=False)
    assert read(a.root, "RULE.md") == "laptop\n"
    assert a.describe(a.head())["kind"] == "resolve"
    assert kicked == [1]


def test_separate_copies_can_be_narrowed_to_either_device(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import patch

    from agent.assets import conflicts, service as assets_service
    from agent.task import approval
    from agent.task import store as st

    store = st.TaskStore(str(tmp_path / "tasks.db"))
    a, b, remote = pair(tmp_path)
    write(a.root, "USER.md", "- name: Zhang\n")
    sync_round(a, remote)
    write(b.root, "USER.md", "- city: Shenzhen\n")
    fake = SimpleNamespace(repo=b, after_local_change=lambda: None)
    monkeypatch.setattr(assets_service, "get_service", lambda: fake)
    with patch.object(st, "_store", store):
        sync_round(b, remote, joining=True, on_applied=lambda r: [conflicts.record(c) for c in r.conflicts])
        assert read(b.root, "USER.md") == "- city: Shenzhen\n- name: Zhang\n"
        [card] = store.list_approvals(status=st.PENDING)
        assert len(card["options"]) == 3 and "phone" in card["options"][1] and "laptop" in card["options"][2]
        approval.decide(card["id"], "approve", choice=2, background=False)
    assert read(b.root, "USER.md") == "- name: Zhang\n"
    assert b.describe(b.head())["kind"] == "resolve"


def test_cards_that_no_longer_ask_anything_are_closed(tmp_path):
    from unittest.mock import patch

    from agent.assets import conflicts
    from agent.task import store as st

    store = st.TaskStore(str(tmp_path / "tasks.db"))

    def card(path, shas):
        store.create_approval(
            task_id=0, label=path, summary="", session_id=f"assets:{path}", options=["a", "b"],
            kind=conflicts.KIND,
            payload={"path": path, "versions": [{"device": "d", "mode": 0o100644, "sha": s} for s in shas]},
        )

    card("skills/skill-creator/scripts/quick_validate.py", ["aa", "bb"])
    card("skills/mine/run.py", ["cc", "cc"])
    card("RULE.md", ["dd", "ee"])
    with patch.object(st, "_store", store):
        assert conflicts.retire_stale() == 2
    assert [c["payload"]["path"] for c in store.list_approvals(status=st.PENDING)] == ["RULE.md"]


def test_a_joined_device_still_shows_its_group_after_a_restart(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    svc, s = _service(tmp_path, monkeypatch)
    s._save_settings({"mode": svc.MODE_KERNEL, "url": "https://hub.example", "joined": True})
    group = {"hub": {"id": "dev_hub", "name": "server"}, "devices": [{"id": "d_1", "name": "laptop"}], "events": []}
    response = MagicMock()
    response.json.return_value = {"status": "success", "group": group}
    monkeypatch.setattr("requests.get", lambda *a, **k: response)
    s._refresh_group()
    assert s.status()["group"] == group

    again = svc.AssetService(s.root, tmp_path / "assets")
    assert again.status()["group"] == group
    again.leave()
    assert svc.AssetService(s.root, tmp_path / "assets").state["group"] is None


# ---------------------------------------------------------------- who changed it

def test_a_version_carries_the_name_of_whoever_changed_it(tmp_path):
    repo = make(tmp_path, "mac")
    write(repo.root, "MEMORY.md", "one")
    write(repo.root, "knowledge/index.md", "- a")
    repo.snapshot()
    write(repo.root, "MEMORY.md", "two")
    write(repo.root, "RULE.md", "by hand")
    write(repo.root, "knowledge/notes/b.md", "b")
    write(repo.root, "knowledge/index.md", "- a\n- b")
    assert repo.credit("Lin", [str(repo.root / "MEMORY.md")])
    assert repo.credit("Wu <x>", [str(repo.root / "knowledge")])
    assert not repo.credit("Lin", ["/etc/hosts", str(repo.root / "config.json")])
    repo.snapshot("dream")

    versions, _ = repo.log(limit=3)
    made = {v["member"]: ([f["path"] for f in v["files"]], v["kind"]) for v in versions}
    assert made == {"": (["RULE.md"], "dream"), "Lin": (["MEMORY.md"], "edit"),
                    "Wu x": (["knowledge/index.md", "knowledge/notes/b.md"], "edit")}
    assert {(v["device_name"], v["device_id"]) for v in versions} == {("mac", "mac")}
    assert [d["name"] for d in repo.authors()] == ["mac"]
    assert [v["member"] for v in repo.log(member="Lin")[0]] == ["Lin"]
    assert repo.snapshot() is None

    # What a command wrote goes by when; a file somebody is on record for stays theirs.
    write(repo.root, "AGENT.md", "new")
    write(repo.root, "RULE.md", "new")
    repo.credit("Lin", [str(repo.root / "RULE.md")])
    assert repo.credit_since("Wu", time.time() - 1)
    repo.snapshot()
    assert {v["member"]: v["files"][0]["path"] for v in repo.log(limit=2)[0]} == {"Lin": "RULE.md", "Wu": "AGENT.md"}

    # A name is used up by the version it went into.
    write(repo.root, "MEMORY.md", "three")
    repo.snapshot()
    assert repo.log(limit=1)[0][0]["member"] == ""
    lin = repo.log(member="Lin")[0][0]["id"].encode()
    repo.restore("MEMORY.md", lin, by="Wu")
    assert repo.log(limit=1)[0][0]["member"] == "Wu"


def test_a_commit_made_elsewhere_keeps_its_author(tmp_path):
    from agent.assets.repo import _device_and_person
    from dulwich.objects import Commit

    c = Commit()
    c.author, c.committer = b"Ann <ann@example.com>", b"GitHub <noreply@github.com>"
    assert _device_and_person(c) == ("Ann", "ann", "")
