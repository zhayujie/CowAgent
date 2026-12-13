import os
import pytest

from agent.knowledge import service as knowledge_service
from agent.knowledge.service import KnowledgeService

def test_directory_cycle_does_not_break_knowledge_listing(tmp_path):
    root = tmp_path / "knowledge"
    (root / "notes").mkdir(parents=True)
    (root / "notes/doc.md").write_text("# Local document")
    try:
        (root / "notes/loop").symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")
    svc = KnowledgeService(str(tmp_path))
    tree = svc.list_tree()
    assert tree["stats"]["pages"] == 1
    assert tree["tree"][0]["children"] == []

def test_external_symlink_titles_are_not_exposed(tmp_path):
    root = tmp_path / "knowledge"
    root.mkdir()
    external = tmp_path / "outside"
    external.mkdir()
    (external / "secret.md").write_text("# Private title")
    try:
        (root / "external").symlink_to(external, target_is_directory=True)
        (root / "secret.md").symlink_to(external / "secret.md")
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")
    tree = KnowledgeService(str(tmp_path)).list_tree()
    assert tree["tree"] == []
    assert tree["root_files"] == []


def test_external_symlink_titles_are_not_exposed_in_graph_or_index(tmp_path):
    root = tmp_path / "knowledge"
    (root / "notes").mkdir(parents=True)
    (root / "notes/local.md").write_text("# Local doc\n", encoding="utf-8")
    external = tmp_path / "outside"
    external.mkdir()
    (external / "secret.md").write_text("# Private title\n", encoding="utf-8")
    try:
        (root / "external").symlink_to(external, target_is_directory=True)
        (root / "secret.md").symlink_to(external / "secret.md")
        (root / "notes/loop").symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")

    svc = KnowledgeService(str(tmp_path))
    graph = svc.build_graph()
    assert {n["id"] for n in graph["nodes"]} == {"notes/local.md"}
    assert all("Private title" not in n["label"] for n in graph["nodes"])

    assert svc.rebuild_index_md() is True
    index_text = (root / "index.md").read_text(encoding="utf-8")
    assert "[Local doc](./notes/local.md)" in index_text
    assert "secret.md" not in index_text
    assert "Private title" not in index_text
    assert "external" not in index_text


def test_graph_and_index_skip_hidden_paths_and_md_named_directories(tmp_path):
    root = tmp_path / "knowledge"
    (root / ".obsidian").mkdir(parents=True)
    (root / ".obsidian/draft.md").write_text("# Hidden draft\n", encoding="utf-8")
    (root / ".secret.md").write_text("# Hidden root\n", encoding="utf-8")
    (root / "folder.md").mkdir()
    (root / "folder.md/inside.md").write_text("# Nested page\n", encoding="utf-8")
    (root / "local.md").write_text("# Local doc\n", encoding="utf-8")

    svc = KnowledgeService(str(tmp_path))
    graph = svc.build_graph()
    assert {n["id"] for n in graph["nodes"]} == {"local.md", "folder.md/inside.md"}

    assert svc.rebuild_index_md() is True
    index_text = (root / "index.md").read_text(encoding="utf-8")
    assert "[Local doc](./local.md)" in index_text
    assert "[Nested page](./folder.md/inside.md)" in index_text
    assert "](./folder.md)" not in index_text
    assert ".obsidian" not in index_text
    assert ".secret.md" not in index_text
    assert "Hidden draft" not in index_text


def test_graph_and_index_skip_junction_directories(tmp_path, monkeypatch):
    root = tmp_path / "knowledge"
    junction_dir = root / "ext_junction"
    junction_dir.mkdir(parents=True)
    (junction_dir / "leaked.md").write_text("# Junction secret\n", encoding="utf-8")
    (root / "local.md").write_text("# Local doc\n", encoding="utf-8")

    target = os.path.normcase(os.path.abspath(str(junction_dir)))
    monkeypatch.setattr(
        knowledge_service,
        "_is_junction",
        lambda path: os.path.normcase(os.path.abspath(path)) == target,
    )

    svc = KnowledgeService(str(tmp_path))
    graph = svc.build_graph()
    assert {n["id"] for n in graph["nodes"]} == {"local.md"}

    assert svc.rebuild_index_md() is True
    index_text = (root / "index.md").read_text(encoding="utf-8")
    assert "[Local doc](./local.md)" in index_text
    assert "ext_junction" not in index_text
    assert "Junction secret" not in index_text


def test_symlinked_knowledge_root_stays_readable_while_child_symlinks_are_skipped(tmp_path):
    real = tmp_path / "real"
    (real / "notes").mkdir(parents=True)
    (real / "notes/a.md").write_text("# Page A\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("# Private outside\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    try:
        (ws / "knowledge").symlink_to(real, target_is_directory=True)
        (real / "leak.md").symlink_to(outside / "secret.md")
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")

    svc = KnowledgeService(str(ws))
    graph = svc.build_graph()
    assert {n["id"] for n in graph["nodes"]} == {"notes/a.md"}

    assert svc.rebuild_index_md() is True
    index_text = (real / "index.md").read_text(encoding="utf-8")
    assert "[Page A](./notes/a.md)" in index_text
    assert "leak.md" not in index_text
    assert "Private outside" not in index_text
