"""ripgrep must search hidden files and dirs like the other backends."""

import shutil

import pytest

from agent.tools.search_files.search_files import SearchFiles


def _files(tool, backend, no_ignore):
    tool._pick_backend = lambda: backend
    result = tool.execute({"pattern": "needle", "path": ".", "no_ignore": no_ignore})
    assert result.status == "success", result.result
    return sorted(m["file"] for m in result.result["matches"])


@pytest.mark.skipif(shutil.which("rg") is None, reason="requires the real ripgrep executable")
@pytest.mark.parametrize("no_ignore, expected", [
    (False, [".github/ci.yml", "main.txt"]),
    (True, [".github/ci.yml", ".venv/lib.py", "main.txt"]),
])
def test_ripgrep_matches_python_backend_for_hidden_paths(tmp_path, no_ignore, expected):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci.yml").write_text("needle\n", encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "lib.py").write_text("needle\n", encoding="utf-8")
    (tmp_path / "main.txt").write_text("needle\n", encoding="utf-8")
    tool = SearchFiles({"cwd": str(tmp_path)})

    assert _files(tool, tool._backend_python, no_ignore) == expected
    assert _files(tool, tool._backend_rg, no_ignore) == expected
