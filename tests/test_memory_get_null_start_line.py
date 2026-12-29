"""An explicit null start_line reads from the first line."""
from pathlib import Path

from agent.tools.memory.memory_get import MemoryGetTool


class _Manager:
    def __init__(self, workspace):
        self.config = type("C", (), {"get_workspace": lambda s: Path(workspace)})()


def _tool(tmp_path):
    tool = MemoryGetTool.__new__(MemoryGetTool)
    tool.memory_manager = _Manager(str(tmp_path))
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "notes.md").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    return tool


def test_null_start_line_reads_from_the_first_line(tmp_path):
    tool = _tool(tmp_path)

    result = tool.execute_tool({"path": "memory/notes.md", "start_line": None, "num_lines": None})

    assert result.status == "success", result.result
    assert "Lines: 1-3 (total: 3)" in result.result
    assert result.result.endswith("alpha\nbeta\ngamma")


def test_start_line_is_still_honored(tmp_path):
    tool = _tool(tmp_path)

    result = tool.execute_tool({"path": "memory/notes.md", "start_line": 2, "num_lines": 1})

    assert result.status == "success", result.result
    assert "Lines: 2-2 (total: 3)" in result.result
    assert result.result.endswith("beta")
