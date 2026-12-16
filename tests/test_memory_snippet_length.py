# encoding:utf-8
"""memory.snippet_max_chars sets how much chunk text each search hit returns."""
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.memory.storage import MemoryChunk, MemoryStorage

TEXT = "invoice " + "x" * 1500


def _storage(tmp_path, **kwargs):
    s = MemoryStorage(tmp_path / "index.db", **kwargs)
    for t in threading.enumerate():
        if t.name == "memory-db-maintenance":
            t.join(timeout=10)
    s.save_chunk(MemoryChunk(
        id="c1", user_id=None, scope="shared", source="memory",
        path="memory/shared/long.md", start_line=1, end_line=1,
        text=TEXT, embedding=[1.0, 0.0], hash="h1",
    ))
    s.conn.commit()
    return s


@pytest.mark.parametrize("kwargs, expected", [
    ({}, TEXT[:500] + "..."),
    ({"snippet_max_chars": 2000}, TEXT),
], ids=["default", "2000"])
def test_snippet_length_follows_config(tmp_path, kwargs, expected):
    s = _storage(tmp_path, **kwargs)
    try:
        keyword = s.search_keyword("invoice")
        vector = s.search_vector([1.0, 0.0])
        assert keyword and vector
        assert {r.snippet for r in keyword + vector} == {expected}
    finally:
        s.close()


def test_invalid_config_value_falls_back(monkeypatch):
    from bridge import agent_initializer

    captured = {}

    class FakeConfig:
        def __init__(self, **kw):
            captured.update(kw)
            raise RuntimeError("stop")

    monkeypatch.setattr("agent.memory.MemoryConfig", FakeConfig)
    monkeypatch.setattr("config.conf", lambda: {"memory": {"snippet_max_chars": "big"}})
    init = agent_initializer.AgentInitializer.__new__(agent_initializer.AgentInitializer)
    try:
        init._setup_memory_system("/tmp/ws")
    except Exception:
        pass
    assert captured.get("snippet_max_chars") == 500
