"""Where an install keeps config.json and its logs."""

import json
import os
import re
import subprocess
import sys

import pytest

from cli.data_root import data_root

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def install(tmp_path, monkeypatch):
    home, project = tmp_path / "home", tmp_path / "CowAgent"
    home.mkdir()
    (project / "cli").mkdir(parents=True)
    (project / "cli" / "data_root.py").write_text("")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("COW_DATA_DIR", raising=False)
    return home, project


def _shell_data_dir(project):
    script = open(os.path.join(ROOT, "run.sh"), encoding="utf-8").read()
    function = re.search(r"^data_dir\(\) \{.*?^\}", script, re.S | re.M).group(0)
    return subprocess.check_output(["bash", "-c", function + "\ndata_dir"], text=True,
                                   env={**os.environ, "BASE_DIR": str(project)}).strip()


def _check(project, expected):
    assert data_root(str(project)) == str(expected)
    if sys.platform != "win32":
        assert _shell_data_dir(project) == str(expected)


def test_new_install_uses_the_home_directory(install):
    home, project = install
    _check(project, home / ".cow")


def test_install_with_config_in_the_project_stays_there(install):
    home, project = install
    (home / ".cow").mkdir()
    (home / ".cow" / "config.json").write_text("{}")
    (project / "config.json").write_text("{}")
    _check(project, project)


def test_variable_wins_over_both(install, monkeypatch):
    home, project = install
    (project / "config.json").write_text("{}")
    monkeypatch.setenv("COW_DATA_DIR", "~/second")
    _check(project, home / "second")


@pytest.mark.skipif(sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="needs a directory this user cannot write to")
def test_unwritable_home_falls_back_to_the_project(install):
    home, project = install
    home.chmod(0o500)
    try:
        _check(project, project)
    finally:
        home.chmod(0o700)


@pytest.mark.skipif(sys.platform == "win32", reason="run.sh")
def test_installer_writes_beside_code_that_only_looks_there(install):
    _, project = install
    (project / "cli" / "data_root.py").unlink()
    assert _shell_data_dir(project) == str(project)


def test_service_cli_and_log_agree(tmp_path):
    env = {**os.environ, "COW_DATA_DIR": str(tmp_path / "data")}
    code = ("import json, config, common.log, cli.utils, cli.commands.process as p, cli.commands.backup as b;"
            "print('R' + json.dumps([config.get_data_root(), cli.utils.get_data_root(), str(b._data_root()),"
            " common.log._log_path(), p._get_log_file()]))")
    out = subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, env=env, text=True)
    got = json.loads(next(line[1:] for line in out.splitlines() if line.startswith("R")))
    data = os.path.realpath(tmp_path / "data")
    assert [os.path.realpath(p) for p in got] == [data] * 3 + [os.path.join(data, "run.log"), os.path.join(data, "nohup.out")]


def test_agent_tools_do_not_open_config(tmp_path, monkeypatch):
    from agent.tools.bash.bash import Bash
    from agent.tools.edit.edit import Edit
    from agent.tools.read.read import Read

    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    config = tmp_path / "config.json"
    config.write_text('{"model": "marker-model"}')
    backup = tmp_path / "config.json.backup.1"
    backup.write_text("{}")
    other = tmp_path / "app"
    other.mkdir()
    (other / "config.json").write_text('{"mine": 1}')

    read = Read({"cwd": str(tmp_path)})
    assert read.execute({"path": "config.json"}).status == "error"
    assert read.execute({"path": str(backup)}).status == "error"
    assert read.execute({"path": "app/config.json"}).status == "success"
    edit = Edit({"cwd": str(tmp_path)}).execute({"path": "config.json", "oldText": "marker", "newText": "x"})
    assert edit.status == "error" and "marker" in config.read_text()

    bash = Bash({"cwd": str(tmp_path)})
    for command in ("cat config.json", f"cat {config}", "cat ./config.json", "cat ~/.cow/config.json", "cat config.json.backup.1"):
        assert bash.execute({"command": command}).status == "error", command
    for command in ("cat app/config.json", "echo my-config.json"):
        assert bash.execute({"command": command}).status == "success", command
