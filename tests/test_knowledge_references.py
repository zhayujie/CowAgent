"""A delete preview reports pages with direct links in the selected knowledge base."""

import pytest

from agent.knowledge.service import KnowledgeService


def page(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_references_are_directional_read_only_and_scoped(tmp_path, monkeypatch):
    shared = tmp_path / "alpha"
    root = shared / "knowledge"
    monkeypatch.setattr("common.state_dir.shared_root", lambda: shared)
    page(root, "guide.md", "[Self](guide.md) [Outgoing](notes.md) [Back](runbooks/release.md)")
    page(root, "notes.md", "# Outgoing only")
    page(root, "runbooks/release.md", "[First](../guide.md) [Again](../guide.md#intro)")
    page(root, "archive/guide.md", "# Retired")
    page(root, "archive/old.md", "[Different](guide.md)")
    page(root, "examples.md", (
        "![Image](guide.md) [Remote](https://example.org/guide.md) "
        "[Missing](missing/guide.md) `[Inline](guide.md)`\n\n"
        "```md\n[Sample](guide.md)\n```\n"
    ))
    for name in ("index.md", "log.md", ".draft.md"):
        page(root, name, "[Guide](guide.md)")
    private = tmp_path / "charlie/knowledge"
    page(private, "guide.md", "# Private")
    page(private, "personal.md", "[Private](guide.md)")
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    for agent, source in (("alpha", "runbooks/release.md"), ("bravo", "runbooks/release.md"),
                          ("charlie", "personal.md")):
        service = KnowledgeService(str(tmp_path / agent))
        reply = service.dispatch("document_references", {"path": "guide.md"})
        assert reply["code"] == 200
        assert reply["payload"] == {"paths": [source], "count": 1, "complete": True}
    assert before == {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}


def test_references_decode_links_and_limit_examples(tmp_path):
    root = tmp_path / "knowledge"
    page(root, "June (final).md", "# June")
    for i in range(7):
        link = '<./June (final).md> "Summary"' if i % 2 else "June%20%28final%29.md#notes"
        page(root, f"{i}.md", f"[June]({link})")
    result = KnowledgeService(str(tmp_path)).document_references("June (final).md")
    assert result == {"paths": [f"{i}.md" for i in range(5)], "count": 7, "complete": True}


def test_incomplete_scan_is_not_reported_as_no_references(tmp_path, monkeypatch):
    root = tmp_path / "knowledge"
    page(root, "target.md", "# Target")
    page(root, "bad.md", "text").write_bytes(b"\xff")
    page(root, "good.md", "[Target](target.md)")
    service = KnowledgeService(str(tmp_path))
    assert service.document_references("target.md") == {"paths": ["good.md"], "count": 1, "complete": False}
    monkeypatch.setattr(service, "REFERENCE_SCAN_SECONDS", 0)
    assert service.document_references("target.md") == {"paths": [], "count": 0, "complete": False}


def test_skip_oversized_sources_and_show_known_links(tmp_path, monkeypatch):
    root = tmp_path / "knowledge"
    page(root, "guide.md", "# Guide")
    page(root, "too-big.md", "[Guide](guide.md)" + "x" * 100)
    page(root, "known.md", "[Guide][doc]\n\n[doc]: guide&#46;md")
    service = KnowledgeService(str(tmp_path))
    monkeypatch.setattr(service, "REFERENCE_PAGE_BYTES", 64)
    assert service.document_references("guide.md") == {
        "paths": ["known.md"], "count": 1, "complete": False,
    }


def test_follow_shared_root_but_skip_nested_links(tmp_path):
    shared = tmp_path / "shared"
    page(shared, "guide.md", "# Guide")
    page(shared, "book.md", "[Read](guide.md)")
    private = page(tmp_path / "private", "secret.md", "[Private](guide.md)")
    try:
        (tmp_path / "knowledge").symlink_to(shared, target_is_directory=True)
        (shared / "other.md").symlink_to(private)
        (shared / "nested").symlink_to(shared, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks unavailable")
    assert KnowledgeService(str(tmp_path)).document_references("guide.md") == {
        "paths": ["book.md"], "count": 1, "complete": True,
    }


@pytest.mark.parametrize("target", ["index.md", "log.md", "../outside.md", "missing.md"])
def test_preview_rejects_invalid_delete_targets(tmp_path, target):
    page(tmp_path / "knowledge", "index.md", "# Index")
    reply = KnowledgeService(str(tmp_path)).dispatch("document_references", {"path": target})
    assert reply["code"] in (403, 404)
