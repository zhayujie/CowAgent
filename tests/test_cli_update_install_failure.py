"""`cow update` must not report success over a service that cannot start.

The Web console updater runs the same two installs through
`cli/update_service.apply_source_update`, which checks every exit status and
rolls the checkout back on failure. The terminal command ran them through a bare
`subprocess.call` and dropped the status, then went on to `ctx.invoke(start)`.
The service it started could not import its own dependencies, so it exited
immediately -- while `start` printed "✓ CowAgent started (PID: ...)".

Checking the exit status alone is not enough either. `run.sh` installs with the
`--break-system-packages` / `--ignore-installed` workarounds on PEP 668 and
Debian systems and deliberately continues past pip errors, while `cow update`
runs a plain `pip install`: on those hosts the requirements step fails on every
update although every dependency is already there. So a failed step only counts
when `import app` fails with it.
"""
import subprocess
from types import SimpleNamespace

import click
import pytest
from click.testing import CliRunner

from cli import update_service
from cli.commands import process


@click.command()
def _stop():
    """Stand-in for `cow stop`: the real one walks the pid file."""


@click.command()
def _start(no_logs=False):
    _start.calls.append(no_logs)


_start.calls = []


@pytest.fixture(autouse=True)
def _reset_start_calls():
    _start.calls = []
    yield
    _start.calls = []


def _completed(returncode, stdout="", stderr=""):
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _prepare(tmp_path, monkeypatch, *, deps_rc=0, editable_rc=0, import_rc=0):
    (tmp_path / ".git").mkdir()
    (tmp_path / "requirements.txt").write_text("")
    monkeypatch.setattr(process, "get_project_root", lambda: str(tmp_path))
    monkeypatch.setattr(process, "_IS_WIN", False)
    monkeypatch.setattr(process, "time", SimpleNamespace(sleep=lambda *_: None))
    monkeypatch.setattr(process, "stop", _stop)
    monkeypatch.setattr(process, "start", _start)
    # The pre-fix code shelled out through `subprocess.call` directly. Keep the
    # red run hermetic (no real pip) and make it fail the way pip does when an
    # install cannot resolve, which is the case this test is about.
    monkeypatch.setattr(process.subprocess, "call", lambda *a, **k: 1)

    seen = []
    checks = []

    def _check(root, python):
        checks.append(root)
        return _completed(import_rc, "", "ModuleNotFoundError: no module named 'dashscope'")

    monkeypatch.setattr(update_service, "is_managed", lambda: False)
    monkeypatch.setattr(update_service, "manage_url", lambda: "")
    monkeypatch.setattr(update_service, "run_git_pull", lambda root, ff_only=False: _completed(0))
    monkeypatch.setattr(update_service, "self_check_app", _check)
    monkeypatch.setattr(
        update_service, "install_requirements",
        lambda root, python, quiet=False: (seen.append("deps"), _completed(deps_rc, "pip said no"))[1],
    )
    monkeypatch.setattr(
        update_service, "install_editable",
        lambda root, python, quiet=False: (seen.append("cli"), _completed(editable_rc, "pip said no"))[1],
    )
    return seen, checks


def test_a_failed_dependency_install_stops_when_the_app_cannot_import(tmp_path, monkeypatch):
    seen, checks = _prepare(tmp_path, monkeypatch, deps_rc=1, import_rc=1)

    result = CliRunner().invoke(process.update)

    assert result.exit_code != 0, "a broken checkout must not be reported as a finished update"
    assert "dependency install failed and CowAgent can no longer import" in result.output
    assert "pip said no" in result.output, "the pip output is the only clue the user gets"
    assert "cow start` to start anyway" in result.output, "aborting without a way forward is a dead end"
    assert _start.calls == [], "the service was started from a half-installed checkout"
    assert seen == ["deps"], "the CLI reinstall should not run after the deps step failed"
    assert len(checks) == 1, "the import check is what distinguishes broken from already-installed"


def test_a_pep_668_host_that_cannot_run_pip_still_gets_its_service(tmp_path, monkeypatch):
    """`run.sh` tolerates pip errors there, and so must `cow update`."""
    seen, checks = _prepare(tmp_path, monkeypatch, deps_rc=1, import_rc=0)

    result = CliRunner().invoke(process.update)

    assert result.exit_code == 0, result.output
    assert "Warning: dependency install reported an error" in result.output
    assert "pip said no" in result.output, "the failure is reported, just not fatal"
    assert seen == ["deps", "cli"]
    assert _start.calls == [False], "the dependencies are already installed; start the service"
    assert len(checks) == 1


def test_a_failed_cli_reinstall_stops_when_the_app_cannot_import(tmp_path, monkeypatch):
    seen, checks = _prepare(tmp_path, monkeypatch, editable_rc=1, import_rc=1)

    result = CliRunner().invoke(process.update)

    assert result.exit_code != 0
    assert "CLI reinstall failed and CowAgent can no longer import" in result.output
    assert _start.calls == []
    assert seen == ["deps", "cli"]
    assert len(checks) == 1


def test_a_clean_update_still_starts_the_service(tmp_path, monkeypatch):
    seen, checks = _prepare(tmp_path, monkeypatch)

    result = CliRunner().invoke(process.update)

    assert result.exit_code == 0, result.output
    assert seen == ["deps", "cli"]
    assert _start.calls == [False]
    assert checks == [], "a successful install needs no import check"
