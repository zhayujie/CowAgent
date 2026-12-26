"""run_in_background and kill are JSON booleans, but models sometimes quote
them. bool("false") is True, so a quoted "false" used to kill the background
command the model only meant to read, or push a command into the background."""

import os
import sys

import pytest

from agent.tools.bash import background
from agent.tools.bash.bash import Bash

SLEEPS = f'"{sys.executable}" -c "import time; print(\'up\'); time.sleep(60)"'
PRINTS = f'"{sys.executable}" -c "print(\'hello-foreground\')"'


@pytest.fixture(autouse=True)
def isolated_registry():
    background.reset()
    yield
    background.reset()


def test_quoted_false_kill_only_reads(tmp_path):
    job = background.start(SLEEPS, str(tmp_path), os.environ.copy())
    for value in ("false", "False", "0"):
        result = Bash({"cwd": str(tmp_path)}).execute_tool({"bash_id": job, "kill": value})
        assert result.status == "success", result.result
        assert "Killed" not in result.result["output"]
        assert background.read(job)["running"], f"kill={value!r} stopped the command"


def test_quoted_true_kill_stops(tmp_path):
    job = background.start(SLEEPS, str(tmp_path), os.environ.copy())
    result = Bash({"cwd": str(tmp_path)}).execute_tool({"bash_id": job, "kill": "true"})
    assert result.status == "success", result.result
    assert "Killed" in result.result["output"]


def test_quoted_false_run_in_background_runs_in_foreground(tmp_path):
    result = Bash({"cwd": str(tmp_path)}).execute_tool(
        {"command": PRINTS, "run_in_background": "false"})
    assert result.status == "success", result.result
    assert "bash_id" not in result.result
    assert "hello-foreground" in str(result.result)
    assert background.list_jobs() == []
