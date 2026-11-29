"""Optional OS sandbox for shell commands."""

import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.security import sandbox
from agent.tools.bash import background
from agent.tools.bash.bash import Bash

_ON = {"agent_security": {"sandbox": True}}
_ON_NO_NET = {"agent_security": {"sandbox": True, "sandbox_network": False}}

mac_only = pytest.mark.skipif(
    sys.platform != "darwin" or not os.path.exists(sandbox.SANDBOX_EXEC),
    reason="needs macOS sandbox-exec",
)


def _agent(mode="workspace-write", roots=(), protected=()):
    return SimpleNamespace(
        effective_permission_mode=lambda: mode,
        write_roots=lambda: list(roots),
        protected_paths=lambda: list(protected),
    )


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    monkeypatch.setattr(sandbox, "_logged", set())
    monkeypatch.setattr(sandbox, "_bwrap_ok", None)
    background.reset()
    yield
    background.reset()


def _wrap(raw, command="echo hi", agent=None, platform=None):
    with patch("config.conf", return_value=raw):
        if platform:
            with patch.object(sandbox.sys, "platform", platform):
                return sandbox.wrap(command, agent or _agent(roots=["/work"]))
        return sandbox.wrap(command, agent or _agent(roots=["/work"]))


# ---------------------------------------------------------------------------
# When it applies
# ---------------------------------------------------------------------------

def test_off_by_default():
    assert _wrap({}) is None
    assert _wrap({"agent_security": {"sandbox": "true"}}) is None


def test_full_access_sessions_are_not_sandboxed():
    assert _wrap(_ON, agent=_agent(mode="full-access")) is None


def test_no_agent_or_broken_agent_runs_as_before():
    with patch("config.conf", return_value=_ON):
        assert sandbox.wrap("echo hi", None) is None
        broken = SimpleNamespace(effective_permission_mode=lambda: 1 / 0)
        assert sandbox.wrap("echo hi", broken) is None


def test_windows_runs_as_before_and_logs_once():
    with patch.object(sandbox.logger, "warning") as warn:
        assert _wrap(_ON, platform="win32") is None
        assert _wrap(_ON, platform="win32") is None
    assert warn.call_count == 1


def test_linux_without_bwrap_runs_as_before():
    with patch.object(sandbox.shutil, "which", return_value=None), \
            patch.object(sandbox.logger, "warning") as warn:
        assert _wrap(_ON, platform="linux") is None
    assert "bwrap" in warn.call_args[0][0]


def test_linux_with_unusable_bwrap_runs_as_before():
    failed = SimpleNamespace(returncode=1, stderr=b"No permissions to create new namespace")
    with patch.object(sandbox.shutil, "which", return_value="/usr/bin/bwrap"), \
            patch.object(sandbox.subprocess, "run", return_value=failed) as run:
        assert _wrap(_ON, platform="linux") is None
        assert _wrap(_ON, platform="linux") is None
    assert run.call_count == 1, "the probe runs once per process"


def test_linux_wraps_with_bwrap(tmp_path):
    root, secret = tmp_path / "root", tmp_path / "root" / "config.json"
    root.mkdir()
    secret.write_text("{}")
    ok = SimpleNamespace(returncode=0, stderr=b"")
    agent = _agent(roots=[str(root)], protected=[str(secret), str(tmp_path / "missing")])
    with patch.object(sandbox.shutil, "which", return_value="/usr/bin/bwrap"), \
            patch.object(sandbox.subprocess, "run", return_value=ok):
        argv = _wrap(_ON_NO_NET, command="echo hi", agent=agent, platform="linux")
    assert argv[0] == "/usr/bin/bwrap"
    assert argv[-4:] == ["--", sandbox.SHELL, "-c", "echo hi"]
    assert "--unshare-net" in argv
    real_root, real_secret = os.path.realpath(root), os.path.realpath(secret)
    bind = argv.index("--bind", argv.index(real_root) - 2)
    ro = len(argv) - 1 - argv[::-1].index(real_secret)
    assert argv[bind + 1] == real_root and ro > bind, "protected files are bound read-only after the roots"
    assert str(tmp_path / "missing") not in argv


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------

def test_seatbelt_profile_shape():
    profile = sandbox.seatbelt_profile(["/w"], ["/w/.env"], network=True)
    assert profile.startswith("(version 1)(allow default)(deny file-write*)")
    assert '(require-all (subpath "/w") (require-not (subpath "/w/.env")))' in profile
    assert "network-outbound" not in profile
    assert "(deny network-outbound (remote ip))" in sandbox.seatbelt_profile(["/w"], [], network=False)


def test_seatbelt_profile_escapes_paths():
    profile = sandbox.seatbelt_profile(['/a"b\\c'], [], network=True)
    assert '(subpath "/a\\"b\\\\c")' in profile


def test_read_only_mode_keeps_only_temp_writable():
    bounds = sandbox.boundary(_agent(mode="read-only", roots=["/work"]))
    assert "/work" not in bounds["writable"]
    assert os.path.realpath(sandbox.tempfile.gettempdir()) in bounds["writable"]


def test_string_runs_through_sh_and_list_runs_as_is():
    with patch.object(sandbox.os.path, "exists", return_value=True):
        argv = _wrap(_ON, command="echo $HOME", platform="darwin")
        assert argv[:2] == [sandbox.SANDBOX_EXEC, "-p"] and argv[3:] == [sandbox.SHELL, "-c", "echo $HOME"]
        argv = _wrap(_ON, command=["ls", "-la"], platform="darwin")
        assert argv[3:] == ["ls", "-la"]


# ---------------------------------------------------------------------------
# Bash tool
# ---------------------------------------------------------------------------

def test_bash_runs_commands_unchanged_when_off(tmp_path, monkeypatch):
    tool = Bash({"cwd": str(tmp_path)})
    tool.context = _agent(roots=[str(tmp_path)])
    seen = []
    monkeypatch.setattr(tool, "_run_streaming",
                        lambda command, *a: seen.append(command) or SimpleNamespace(returncode=0, stdout="ok", stderr=""))
    with patch("config.conf", return_value={}):
        tool.execute({"command": "echo ok"})
    assert seen == ["echo ok"]


def _sandboxed_box(tmp_path, monkeypatch):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    secret = root / "mcp.json"
    secret.write_text("{}")
    # pytest's tmp_path lives under the temp directory, which the sandbox
    # keeps writable; leave it out so "outside" really is outside.
    monkeypatch.setattr(sandbox, "_temp_dirs", lambda: [])
    tool = Bash({"cwd": str(root)})
    tool.context = _agent(roots=[str(root)], protected=[str(secret)])
    return tool, root, outside, secret


@mac_only
def test_bash_sandbox_enforces_the_write_boundary(tmp_path, monkeypatch):
    tool, root, outside, secret = _sandboxed_box(tmp_path, monkeypatch)
    with patch("config.conf", return_value=_ON):
        inside = tool.execute({"command": "echo ok > inside.txt && cat inside.txt"})
        blocked = tool.execute({"command": f"echo x > {outside}/a.txt"})
        guarded = tool.execute({"command": f"echo '{{\"x\":1}}' > {secret}"})
    assert inside.status == "success" and (root / "inside.txt").read_text().strip() == "ok"
    assert blocked.status == "error" and not (outside / "a.txt").exists()
    assert "OS sandbox" in blocked.result["output"]
    assert guarded.status == "error" and secret.read_text() == "{}"


@mac_only
def test_bash_sandbox_covers_background_jobs(tmp_path, monkeypatch):
    tool, root, outside, _ = _sandboxed_box(tmp_path, monkeypatch)
    with patch("config.conf", return_value=_ON):
        started = tool.execute({"command": f"echo x > {outside}/bg.txt", "run_in_background": True})
    job_id = started.result["bash_id"]
    deadline = time.time() + 10
    state = background.read(job_id)
    while state["running"] and time.time() < deadline:
        time.sleep(0.05)
        state = background.read(job_id)
    assert state["exit_code"] != 0 and not (outside / "bg.txt").exists()
    assert background.list_jobs()[0]["command"] == f"echo x > {outside}/bg.txt"


@mac_only
def test_bash_sandbox_off_writes_anywhere(tmp_path, monkeypatch):
    tool, _, outside, _ = _sandboxed_box(tmp_path, monkeypatch)
    with patch("config.conf", return_value={}):
        result = tool.execute({"command": f"echo x > {outside}/a.txt"})
    assert result.status == "success" and (outside / "a.txt").exists()
