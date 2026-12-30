import os
from pathlib import Path

from agent.memory.manager import _memory_markdown_files


def test_memory_scan_prunes_excluded_subtrees(tmp_path, monkeypatch):
    for name in ["users/alice/note.md", "users/alice/.cache/deep/note.md",
                 "dreams/archive/note.md", ".hidden.md"]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    scanned = []
    scandir = os.scandir

    def record(path):
        scanned.append(Path(path).relative_to(tmp_path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", record)
    assert list(_memory_markdown_files(tmp_path)) == [tmp_path / "users/alice/note.md"]
    assert set(scanned) == {Path("."), Path("users"), Path("users/alice")}
