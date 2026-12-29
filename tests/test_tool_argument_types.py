"""Number and boolean tool arguments a model sends quoted ("offset": "2",
"kill": "false") are converted once, in BaseTool.execute_tool, for every tool
that declares them as such."""

import os
import sys

import pytest

from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.bash import background
from agent.tools.bash.bash import Bash
from agent.tools.edit.edit import Edit
from agent.tools.memory.memory_search import MemorySearchTool
from agent.tools.read.read import Read
from agent.tools.search_files.search_files import SearchFiles


class _Echo(BaseTool):
    name = "echo"
    params = {"type": "object", "properties": {
        "n": {"type": "integer"}, "s": {"type": "string"}, "b": {"type": "boolean"},
        "f": {"type": "number"}, "either": {"type": ["number", "null"]},
    }}

    def execute(self, params):
        return ToolResult.success(params)


@pytest.mark.parametrize("raw, expected", [("2", 2), (" 2 ", 2), ("2.0", 2), (2.0, 2), (2, 2)])
def test_integer_arguments_are_converted(raw, expected):
    result = _Echo().execute_tool({"n": raw, "s": "7"})
    assert result.status == "success"
    assert result.result == {"n": expected, "s": "7"}


@pytest.mark.parametrize("raw", ["two", "2.5", True])
def test_a_non_integer_is_refused_with_the_argument_name(raw):
    result = _Echo().execute_tool({"n": raw})
    assert result.status == "error"
    assert "n must be an integer" in result.result


@pytest.mark.parametrize("raw, expected", [("0.3", 0.3), (" 2 ", 2), (0.3, 0.3), (2, 2)])
def test_number_arguments_are_converted(raw, expected):
    assert _Echo().execute_tool({"f": raw, "either": "7"}).result == {"f": expected, "either": "7"}


@pytest.mark.parametrize("raw", ["high", "nan", True, [1]])
def test_a_non_number_is_refused_with_the_argument_name(raw):
    result = _Echo().execute_tool({"f": raw})
    assert result.status == "error"
    assert "f must be a number" in result.result


@pytest.mark.parametrize("raw, expected", [
    ("false", False), ("False", False), (" false ", False), ("0", False), ("", False), (False, False),
    ("true", True), ("True", True), ("1", True), (True, True), (1, True),
])
def test_boolean_arguments_are_converted(raw, expected):
    result = _Echo().execute_tool({"b": raw, "s": "false"})
    assert result.result == {"b": expected, "s": "false"}


def test_a_missing_boolean_is_left_to_the_tool():
    assert _Echo().execute_tool({"b": None}).result == {"b": None}


def test_search_respects_a_quoted_false(tmp_path):
    (tmp_path / "a.txt").write_text("Hello\n", encoding="utf-8")
    tool = SearchFiles({"cwd": str(tmp_path)})

    assert tool.execute_tool({"pattern": "hello", "ignore_case": "false"}).result["match_count"] == 0
    assert tool.execute_tool({"pattern": "hello", "ignore_case": "true"}).result["match_count"] == 1


def test_a_quoted_false_does_not_replace_every_occurrence(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("port = 80\nbackup = 80\n", encoding="utf-8")
    edit = {"path": str(path), "oldText": "80", "newText": "8080"}

    refused = Edit({"cwd": str(tmp_path)}).execute_tool({**edit, "replaceAll": "false"})
    assert refused.status == "error"
    assert "2 occurrences" in refused.result

    assert Edit({"cwd": str(tmp_path)}).execute_tool({**edit, "replaceAll": "true"}).status == "success"
    assert path.read_text(encoding="utf-8") == "port = 8080\nbackup = 8080\n"


def test_a_quoted_false_does_not_kill_a_background_command(tmp_path):
    background.reset()
    try:
        job = background.start(f'"{sys.executable}" -c "import time; time.sleep(60)"', str(tmp_path),
                               os.environ.copy())
        bash = Bash({"cwd": str(tmp_path)})
        assert bash.execute_tool({"bash_id": job, "kill": "false"}).status == "success"
        assert background.read(job)["running"]
        assert "Killed" in bash.execute_tool({"bash_id": job, "kill": "true"}).result["output"]
    finally:
        background.reset()


def test_memory_search_passes_a_quoted_min_score_as_a_number():
    seen = []

    async def search(**kwargs):
        seen.append(kwargs["min_score"])
        return []

    tool = MemorySearchTool(type("Manager", (), {"search": staticmethod(search)})())
    tool.execute_tool({"query": "q", "min_score": "0.3"})
    assert seen == [0.3]


def test_read_accepts_quoted_offset_and_limit(tmp_path):
    path = tmp_path / "f.txt"
    path.write_text("\n".join(f"line{i}" for i in range(1, 13)) + "\n", encoding="utf-8")
    tool = Read({"cwd": str(tmp_path)})

    quoted = tool.execute_tool({"path": str(path), "offset": "4", "limit": "2"})
    plain = tool.execute_tool({"path": str(path), "offset": 4, "limit": 2})

    assert quoted.status == "success", quoted.result
    assert quoted.result["content"] == plain.result["content"]
    assert quoted.result["content"].startswith("4|line4\n5|line5")


def test_memory_get_refuses_a_non_positive_num_lines():
    from agent.tools.memory.memory_get import MemoryGetTool

    tool = MemoryGetTool.__new__(MemoryGetTool)
    result = tool.execute_tool({"path": "MEMORY.md", "num_lines": "0"})
    assert result.status == "error"
    assert "num_lines must be a positive" in result.result
