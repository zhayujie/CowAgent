"""A command that exits 0 still has to report what it wrote to stderr.

Tools such as pip, git and curl exit 0 while printing warnings to stderr. The
bash tool dropped them whenever stdout was non-empty, so the agent never saw
the warning and was not told that something had been left out.
"""

import pytest

from agent.tools.bash.bash import Bash

posix_only = pytest.mark.skipif(Bash._IS_WIN, reason="POSIX shell command")


@pytest.fixture
def tool(tmp_path):
    return Bash({"cwd": str(tmp_path)})


@posix_only
def test_stderr_is_reported_after_stdout_on_success(tool):
    result = tool.execute({"command": "echo imported 3 rows; echo 'WARNING: 2 rows skipped' >&2"})

    assert result.status == "success"
    assert result.result["output"] == "imported 3 rows\n\n[stderr]\nWARNING: 2 rows skipped"


@posix_only
def test_success_without_stderr_is_unchanged(tool):
    result = tool.execute({"command": "echo clean"})

    assert result.result["output"] == "clean\n"


@posix_only
def test_a_long_stderr_section_is_capped(tool):
    result = tool.execute({"command": "echo done; seq 500 | sed 's/^/warn-/' >&2"})
    output = result.result["output"]

    assert output.startswith("done\n\n[stderr]\nwarn-")
    assert output.endswith("warn-500\n\n[stderr truncated]")
    assert "warn-1\n" not in output
