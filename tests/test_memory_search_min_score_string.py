# encoding:utf-8
"""
memory_search declares `min_score` as a JSON "number". BaseTool only coerces
"integer" arguments, so a model that quoted the threshold ("0.3") had the
string reach MemoryManager.search, where `score >= "0.3"` raised and the whole
search came back as "Error searching memory: ...".
"""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.memory.manager import MemoryManager
from agent.memory.storage import SearchResult
from agent.tools.memory.memory_search import MemorySearchTool


def _result(label):
    return SearchResult(
        path=f"memory/shared/{label}.md",
        start_line=1,
        end_line=1,
        score=0.5,
        snippet=f"snippet {label}",
        source="memory",
        user_id=None,
    )


def _manager(keyword_hits):
    # search() only reaches the config, the storage and the reranker hook.
    manager = MemoryManager.__new__(MemoryManager)
    manager.reranker = None
    manager.embedding_provider = None
    manager._dirty = False
    manager.config = SimpleNamespace(
        max_results=10,
        min_score=0.1,
        sync_on_search=False,
        vector_weight=0.7,
        keyword_weight=0.3,
    )
    manager.storage = SimpleNamespace(search_keyword=lambda **_: keyword_hits)
    return manager


class TestMemorySearchStringMinScore(unittest.TestCase):
    def _run(self, min_score):
        tool = MemorySearchTool(_manager([_result("a"), _result("b")]))
        return tool.execute_tool({"query": "snippet", "min_score": min_score})

    def test_quoted_min_score_is_used_as_a_number(self):
        result = self._run("0.3")
        self.assertEqual(result.status, "success", result.result)
        self.assertIn("Found 2 relevant memories", result.result)

    def test_quoted_min_score_still_filters(self):
        # The two hits fuse to 1.0 and 0.984, so 0.99 keeps only the first.
        result = self._run("0.99")
        self.assertEqual(result.status, "success", result.result)
        self.assertIn("Found 1 relevant memories", result.result)

    def test_non_numeric_min_score_is_rejected_clearly(self):
        result = self._run("high")
        self.assertEqual(result.status, "error")
        self.assertIn("min_score must be a number", result.result)


if __name__ == "__main__":
    unittest.main()
