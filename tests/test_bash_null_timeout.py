"""An explicit null timeout runs the command with the default timeout."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.tools.bash.bash import Bash  # noqa: E402


@pytest.mark.skipif(sys.platform == "win32", reason="uses a POSIX shell command")
def test_null_timeout_uses_the_default(tmp_path):
    tool = Bash({"cwd": str(tmp_path)})

    result = tool.execute_tool({"command": "echo hello", "timeout": None})

    assert result.status == "success", result.result
    assert "hello" in result.result["output"]


@pytest.mark.skipif(sys.platform == "win32", reason="uses a POSIX shell command")
def test_invalid_timeout_is_still_rejected(tmp_path):
    tool = Bash({"cwd": str(tmp_path)})

    result = tool.execute_tool({"command": "echo hello", "timeout": 0})

    assert result.status == "error"
    assert "timeout must be a positive integer" in result.result
