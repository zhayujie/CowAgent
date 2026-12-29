"""An explicit null max_results searches with the default limit."""
from agent.tools.search_files.search_files import SearchFiles


def _make_tool(tmp_path):
    tool = SearchFiles({"cwd": str(tmp_path)})
    tool._pick_backend = lambda: tool._backend_python
    return tool


def test_null_max_results_uses_the_default(tmp_path):
    (tmp_path / "notes.txt").write_text("TARGET here\n", encoding="utf-8")
    tool = _make_tool(tmp_path)

    result = tool.execute_tool({"pattern": "TARGET", "max_results": None})

    assert result.status == "success", result.result
    assert "TARGET here" in str(result.result)


def test_invalid_max_results_is_still_rejected(tmp_path):
    tool = _make_tool(tmp_path)

    result = tool.execute_tool({"pattern": "TARGET", "max_results": 0})

    assert result.status == "error"
    assert "max_results must be a positive integer" in result.result
