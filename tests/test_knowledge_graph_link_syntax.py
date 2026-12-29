"""The knowledge graph keeps edges for links the document viewer can open."""

import pytest

from agent.knowledge.service import KnowledgeService


def make_graph(tmp_path, files):
    root = tmp_path / "knowledge"
    root.mkdir()
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content + "\n", encoding="utf-8")
    return KnowledgeService(str(tmp_path), object()).build_graph()


def edges(graph):
    return {(link["source"], link["target"]) for link in graph["links"]}


@pytest.mark.parametrize("link", [
    '[RAG](../concepts/rag.md "Retrieval basics")',
    "[RAG](../concepts/rag.md 'Retrieval basics')",
    "[RAG](../concepts/rag.md (Retrieval basics))",
    '[RAG](<../concepts/rag.md> "Retrieval basics")',
])
def test_graph_keeps_links_with_markdown_titles(tmp_path, link):
    graph = make_graph(tmp_path, {
        "concepts/rag.md": "# RAG",
        "entities/source.md": link,
    })
    assert edges(graph) == {("entities/source.md", "concepts/rag.md")}


@pytest.mark.parametrize("target,link", [
    ("Python (legacy).md", "[Python](<Python (legacy).md>)"),
    ("Python (legacy).md", "[Python](<Python (legacy).md#details>)"),
    ("Python (legacy).md", '[Python](<Python (legacy).md> "Legacy")'),
    ("Python_(legacy).md", "[Python](Python_(legacy).md)"),
    ("Python (legacy).md", "[Python](Python%20%28legacy%29.md)"),
    ("Python (legacy.md", "[Python](<Python (legacy.md>)"),
])
def test_graph_keeps_links_to_filenames_with_parentheses(tmp_path, target, link):
    graph = make_graph(tmp_path, {
        target: "# Python",
        "source.md": link,
    })
    assert edges(graph) == {("source.md", target)}


def test_graph_preserves_existing_links_and_ignores_external_links(tmp_path):
    graph = make_graph(tmp_path, {
        "a.md": "# A",
        "b.md": "# B",
        "c d.md": "# C",
        "e.md": "# E",
        "source.md": (
            "[A](a.md) [B](b.md#section) [C](<c d.md>) "
            '[External](https://example.com/e.md "External") '
            "[Text](missing.txt)"
        ),
    })
    assert edges(graph) == {("source.md", "a.md"), ("source.md", "b.md"), ("source.md", "c d.md")}
