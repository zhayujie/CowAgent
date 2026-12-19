"""memory_search date range: filters daily diaries only, falls back when the range is empty."""
import asyncio

import pytest

from agent.memory.config import MemoryConfig
from agent.memory.manager import MemoryManager
from agent.tools.memory.memory_search import MemorySearchTool


@pytest.fixture
def manager(tmp_path):
    memory = tmp_path / "memory"
    memory.mkdir()
    (memory / "2026-11-02.md").write_text("Discussed ORCHIDPLAN launch timeline.\n", encoding="utf-8")
    (memory / "2026-11-20.md").write_text("Revised ORCHIDPLAN budget numbers.\n", encoding="utf-8")
    (memory / "2026-11-27.md").write_text("Shipped ORCHIDPLAN beta to testers.\n", encoding="utf-8")
    (tmp_path / "MEMORY.md").write_text("- ORCHIDPLAN owner is Alice.\n", encoding="utf-8")
    mgr = MemoryManager(MemoryConfig(workspace_root=str(tmp_path)))
    asyncio.run(mgr.sync())
    yield mgr
    mgr.storage.close()


def _search(manager, **args):
    result = MemorySearchTool(manager).execute({"query": "ORCHIDPLAN", "min_score": 0, **args})
    return result.status, str(result.result)


def test_without_range_all_files_are_searched(manager):
    status, out = _search(manager)
    assert status == "success"
    for path in ("2026-11-02.md", "2026-11-20.md", "2026-11-27.md", "MEMORY.md"):
        assert path in out


def test_range_drops_out_of_range_diaries_but_keeps_undated_files(manager):
    status, out = _search(manager, date_from="2026-11-16", date_to="2026-11-22")
    assert status == "success"
    assert "2026-11-20.md" in out
    assert "2026-11-02.md" not in out and "2026-11-27.md" not in out
    assert "MEMORY.md" in out
    assert "all dates" not in out


@pytest.mark.parametrize("args", [{"date_from": "2026-11-21"}, {"date_to": "2026-11-20"}],
                         ids=["from-only", "to-only"])
def test_open_ended_range(manager, args):
    _, out = _search(manager, **args)
    if "date_from" in args:
        assert "2026-11-27.md" in out and "2026-11-20.md" not in out
    else:
        assert "2026-11-20.md" in out and "2026-11-27.md" not in out


def test_reversed_range_is_swapped(manager):
    _, out = _search(manager, date_from="2026-11-22", date_to="2026-11-16")
    assert "2026-11-20.md" in out and "2026-11-02.md" not in out


def test_range_with_no_diary_falls_back_to_all_dates(manager):
    status, out = _search(manager, date_from="2025-01-01", date_to="2025-01-31")
    assert status == "success"
    assert "showing results from all dates" in out
    assert "2026-11-02.md" in out and "2026-11-27.md" in out


def test_invalid_date_is_rejected(manager):
    status, out = _search(manager, date_from="last week")
    assert status == "error"
    assert "YYYY-MM-DD" in out


def test_date_fallback_counts_only_the_hits_returned_to_the_agent(tmp_path):
    (tmp_path / "MEMORY.md").write_text(MemorySearchTool.description, encoding="utf-8")
    manager = MemoryManager(MemoryConfig(workspace_root=str(tmp_path)))
    try:
        asyncio.run(manager.sync())
        tool = MemorySearchTool(manager)
        # With feedback disabled this gives the unfiltered scores without
        # counting a hit on the fresh index.
        direct = tool.execute({"query": "memory"})
        assert direct.status == "success"
        manager.config.hit_boost_weight = 0.05
        result = tool.execute({"query": "memory", "date_from": "2026-11-01"})
        assert result.status == "success"
        assert "showing results from all dates" in result.result
        assert "MEMORY.md" in result.result
        hits = manager.storage.conn.execute(
            "SELECT hit_count FROM chunks WHERE path = 'MEMORY.md'"
        ).fetchone()
        assert hits[0] == 1
        assert result.result.endswith(direct.result)
    finally:
        manager.close()
