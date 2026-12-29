"""A service started from an agent's shell keeps its own workspace.

Scripts get AGENT_WORKSPACE set to their working directory, which is also the
variable that overrides ``agent_workspace``. ``cow self-restart`` run by an
agent handed it to the new service, which then came up in that directory.
"""

import json
import os
import subprocess
import sys

import pytest

from agent.tools.bash.bash import Bash

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

STARTUP = """\
import json, os, sys
sys.path.insert(0, sys.argv[1])
import config
config.load_config()
print("RESULT" + json.dumps([config.conf().get("agent_workspace"), os.environ["AGENT_WORKSPACE"]]))
"""


@pytest.fixture
def service(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "config.json").write_text(
        json.dumps({"agent_workspace": str(tmp_path / "configured")}), encoding="utf-8"
    )
    project = tmp_path / "project"
    project.mkdir()
    (project / "startup.py").write_text(STARTUP, encoding="utf-8")
    monkeypatch.setenv("COW_DATA_DIR", str(data))
    monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
    monkeypatch.delenv("COW_SERVICE_AGENT_WORKSPACE", raising=False)
    return tmp_path


def _loaded(output):
    line = next(line for line in output.splitlines() if line.startswith("RESULT"))
    return json.loads(line[len("RESULT"):])


def _start_from_bash(project):
    result = Bash({"cwd": str(project)}).execute(
        {"command": f'"{sys.executable}" startup.py "{ROOT}"', "timeout": 60}
    )
    assert result.status == "success", result.result
    return _loaded(result.result["output"])


def test_config_json_workspace_survives_a_start_from_bash(service):
    project = service / "project"
    assert _start_from_bash(project) == [str(service / "configured"), str(project)]


def test_environment_workspace_survives_a_start_from_bash(service, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(service / "from-env"))
    project = service / "project"
    assert _start_from_bash(project) == [str(service / "from-env"), str(project)]


def test_a_service_started_from_bash_can_start_another(service, monkeypatch):
    # What the restarted service's own environment looks like.
    monkeypatch.setenv("AGENT_WORKSPACE", str(service / "earlier-project"))
    monkeypatch.setenv("COW_SERVICE_AGENT_WORKSPACE", "")
    project = service / "project"
    assert _start_from_bash(project) == [str(service / "configured"), str(project)]


def test_agent_workspace_variable_still_overrides_config(service, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(service / "from-env"))
    output = subprocess.check_output([sys.executable, str(service / "project" / "startup.py"), ROOT], text=True)
    assert _loaded(output) == [str(service / "from-env")] * 2
