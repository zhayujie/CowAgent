"""Markdown selection shared by incremental sync and the local index audit."""
from pathlib import Path


def memory_note(relative: Path) -> bool:
    # Dream diaries are reflections whose facts have already gone into MEMORY.md.
    return (relative.match("*.md") and "dreams" not in relative.parts
            and not any(part.startswith(".") for part in relative.parts))


def knowledge_page(relative: Path) -> bool:
    # Root bookkeeping files restate pages. Nested namesakes are real pages.
    return relative.match("*.[mM][dD]") and relative.parts not in (("index.md",), ("log.md",))
