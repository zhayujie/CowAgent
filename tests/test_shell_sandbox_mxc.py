"""The shell sandbox on Windows, through Microsoft MXC."""

import base64
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.security import mxc, outbound, sandbox
from agent.tools.bash import background
from agent.tools.bash.bash import Bash

_ON = {"agent_security": {"sandbox": True, "sandbox_mxc": True}}


def _agent(mode="workspace-write", roots=(), protected=()):
    return SimpleNamespace(
        effective_permission_mode=lambda: mode,
        write_roots=lambda: list(roots),
        protected_paths=lambda: list(protected),
    )


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    monkeypatch.setattr(sandbox, "_logged", set())
    monkeypatch.setattr(mxc, "_probed", set())
    monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", "")
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath")
    # tmp_path lies in the temp directory, which the sandbox keeps writable.
    monkeypatch.setattr(sandbox, "_temp_dirs", lambda: [])
    background.reset()
    yield
    background.reset()


# ---------------------------------------------------------------------------
# On any system: when it applies, what it asks for, when it refuses
# ---------------------------------------------------------------------------

@pytest.fixture
def windows(monkeypatch):
    """Windows with a working MXC; yields the folders that were kept open."""
    opened, closed = {}, []

    def open_folder(path, *_):
        opened[len(opened) + 1] = path
        return len(opened)

    monkeypatch.setattr(sandbox.sys, "platform", "win32")
    monkeypatch.setattr(mxc, "_winapi", SimpleNamespace(CreateFile=open_folder, CloseHandle=closed.append))
    monkeypatch.setattr(mxc, "_find", lambda writable: os.path.realpath("/mxc/x64/wxc-exec.exe"))
    monkeypatch.setattr(mxc, "_check", lambda exe: None)
    return SimpleNamespace(opened=opened, closed=closed)


def _wrap(raw, command="echo hi", agent=None, cwd=None, env=None):
    with patch("config.conf", return_value=raw):
        return sandbox.wrap(command, agent, cwd=cwd, env=env)


def _request(env):
    return json.loads(base64.b64decode(env["MXC_CONFIG_BASE64"]))


@pytest.mark.parametrize("settings", [{}, {"sandbox": True}, {"sandbox_mxc": True},
                                      {"sandbox": True, "sandbox_mxc": "true"}])
def test_mxc_needs_both_settings(windows, monkeypatch, settings):
    monkeypatch.setattr(mxc, "wrap", lambda *a: pytest.fail("MXC was started"))
    assert _wrap({"agent_security": settings}, agent=_agent()) is None


def test_the_log_says_how_to_turn_it_on(windows):
    with patch.object(sandbox.logger, "warning") as warn:
        _wrap({"agent_security": {"sandbox": True}}, agent=_agent())
    message = warn.call_args[0][0]
    assert "sandbox_mxc" in message and "telemetry" in message and mxc.DOCS in message


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_the_setting_changes_nothing_elsewhere(monkeypatch, platform):
    monkeypatch.setattr(sandbox.sys, "platform", platform)
    monkeypatch.setattr(mxc, "wrap", lambda *a: pytest.fail("MXC was started"))
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: None)
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", "/nonexistent")
    assert _wrap(_ON, agent=_agent()) is None


def test_the_request_carries_the_boundary_and_the_environment(windows, tmp_path, monkeypatch):
    root, key = tmp_path / "root", tmp_path / "creds.env"
    root.mkdir()
    key.write_text("dummy")
    monkeypatch.setattr(sandbox, "_configured_hidden", lambda: [str(key)])
    agent = _agent(roots=[str(root)], protected=[str(root / "mcp.json"), str(tmp_path / "config.json")])
    env = {"DEMO_KEY": "dummy", "MXC_CONFIG_BASE64": "old", "NODEFAULTCURRENTDIRECTORYINEXEPATH": "1"}
    argv = _wrap({"agent_security": {**_ON["agent_security"], "sandbox_network": False}},
                 "echo 中文", agent, str(root), env)
    asked = _request(env)
    real_root = os.path.realpath(root)
    assert argv[1:] == ["--config-env"] and "dummy" not in " ".join(argv)
    assert asked["filesystem"]["readwritePaths"] == [real_root]
    assert "C:\\" in asked["filesystem"]["readonlyPaths"]
    assert asked["filesystem"]["readonlyPaths"][26:] == [os.path.join(real_root, "mcp.json")], \
        "what lies outside the roots is read-only already"
    assert asked["filesystem"]["deniedPaths"] == [os.path.realpath(key)]
    assert asked["network"] == {"egress": {"default": "deny"},
                                "ingress": {"default": "deny", "hostLoopback": "deny"}}
    assert asked["process"]["cwd"] == str(root)
    assert not [e for e in asked["process"]["env"] if e.startswith(("MXC_", "NODEFAULT"))]
    assert asked["process"]["env"] == ["DEMO_KEY=dummy", 'COW_SHELL_COMMAND="echo 中文"']


def test_an_argv_runs_as_is_and_the_network_is_open_by_default(windows, tmp_path):
    env = {}
    _wrap(_ON, ["pwsh", "-File", "a b.ps1"], _agent(roots=[str(tmp_path)]), str(tmp_path), env)
    asked = _request(env)
    assert asked["process"]["commandLine"] == 'pwsh -File "a b.ps1"' and asked["process"]["env"] == []
    assert asked["network"]["egress"]["default"] == "allow"


def test_read_only_sessions_get_no_writable_root(windows, tmp_path):
    env = {}
    _wrap(_ON, agent=_agent("read-only", [str(tmp_path)]), cwd=str(tmp_path), env=env)
    assert _request(env)["filesystem"]["readwritePaths"] == []


def test_folders_above_protected_files_stay_open_while_the_command_runs(windows, tmp_path):
    protected = tmp_path / "agents" / "gone" / "mcp.json"
    argv = _wrap(_ON, agent=_agent(roots=[str(tmp_path)], protected=[str(protected)]), cwd=str(tmp_path))
    real = os.path.realpath(tmp_path)
    assert sorted(windows.opened.values()) == [os.path.join(real, "agents"), os.path.join(real, "agents", "gone")]
    assert protected.parent.is_dir() and not protected.exists(), "MXC needs the folder, not the file"
    assert windows.closed == []
    argv.close()
    assert sorted(windows.closed) == [1, 2]


def test_a_writable_folder_in_another_one_stays_open_too(windows, tmp_path):
    (tmp_path / "project").mkdir()
    argv = _wrap(_ON, agent=_agent(roots=[str(tmp_path), str(tmp_path / "project")]), cwd=str(tmp_path))
    assert list(windows.opened.values()) == [os.path.realpath(tmp_path / "project")]
    argv.close()


def test_full_access_sessions_are_not_sandboxed(windows):
    assert _wrap(_ON, agent=_agent("full-access")) is None


def test_a_command_without_a_session_follows_the_global_mode(windows):
    with patch("agent.permission.global_mode", return_value="full-access"):
        assert _wrap(_ON) is None
    with patch("agent.permission.global_mode", return_value="workspace-write"), \
            pytest.raises(mxc.SandboxRefused, match="no session"):
        _wrap(_ON)


def _broken(name):
    agent = _agent()
    setattr(agent, name, lambda: 1 / 0)
    return agent


@pytest.mark.parametrize("name", ["effective_permission_mode", "protected_paths"])
def test_an_unreadable_boundary_is_refused(windows, name):
    with pytest.raises(mxc.SandboxRefused, match="could not be prepared"):
        _wrap(_ON, agent=_broken(name))


def test_a_folder_that_cannot_be_kept_open_is_refused(windows, tmp_path, monkeypatch):
    def fail(*_):
        raise OSError("in use")

    monkeypatch.setattr(mxc._winapi, "CreateFile", fail)
    agent = _agent(roots=[str(tmp_path)], protected=[str(tmp_path / "a" / "mcp.json")])
    with pytest.raises(mxc.SandboxRefused, match="in use"):
        _wrap(_ON, agent=agent, cwd=str(tmp_path))


def test_a_too_large_request_is_refused(windows, tmp_path):
    env = {"BIG": "x" * 30000}
    with pytest.raises(mxc.SandboxRefused, match="too large"):
        _wrap(_ON, agent=_agent(roots=[str(tmp_path)]), cwd=str(tmp_path), env=env)
    assert "MXC_CONFIG_BASE64" not in env


def test_missing_mxc_is_refused(windows, monkeypatch):
    monkeypatch.setattr(mxc, "_find", lambda writable: None)
    with pytest.raises(mxc.SandboxRefused, match="MXC_BIN_DIR"):
        _wrap(_ON, agent=_agent())


@pytest.mark.parametrize("code, stdout, expected", [
    (0, b'{"tier": "base-container"}', None),
    (0, b'{"tier": "appcontainer-dacl"}', "26100.9278"),
    (0, b'{"error": "native PSEC is not available"}', "26100.9278"),
    (1, b'{"tier": "base-container"}', "exit code 1"),
    (0, b"not json", "failed"),
])
def test_only_the_tier_that_enforces_everything_is_accepted(code, stdout, expected):
    with patch.object(mxc.subprocess, "run", return_value=SimpleNamespace(returncode=code, stdout=stdout)) as run:
        if expected is None:
            mxc._check("wxc-exec.exe")
            mxc._check("wxc-exec.exe")
            assert run.call_count == 1, "a passed probe is remembered"
            return
        for _ in range(2):
            with pytest.raises(mxc.SandboxRefused, match=expected):
                mxc._check("wxc-exec.exe")
        assert run.call_count == 2, "a failed one is tried again"


def test_wxc_exec_is_not_taken_from_a_relative_or_writable_folder(tmp_path, monkeypatch):
    for name in ("work", "installed", "bin/x64"):
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name / "wxc-exec.exe").write_text("")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MXC_BIN_DIR", raising=False)
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join(["work", "", str(tmp_path / "work"), str(tmp_path / "installed")]))
    work = os.path.realpath(tmp_path / "work")
    assert mxc._find([work]) == os.path.realpath(tmp_path / "installed" / "wxc-exec.exe")
    monkeypatch.setenv("MXC_BIN_DIR", str(tmp_path / "bin"))
    assert mxc._find([work]) == os.path.realpath(tmp_path / "bin" / "x64" / "wxc-exec.exe")
    monkeypatch.delenv("MXC_BIN_DIR")
    monkeypatch.setenv("PATH", str(tmp_path / "work"))
    assert mxc._find([work]) is None


@pytest.mark.skipif(sys.platform != "win32", reason="makes Windows folder links")
def test_wxc_exec_is_not_taken_through_a_link_in_a_writable_folder(tmp_path, monkeypatch):
    import _winapi

    work, mxc_dir = tmp_path / "work", tmp_path / "mxc" / "x64"
    work.mkdir()
    mxc_dir.mkdir(parents=True)
    (mxc_dir / "wxc-exec.exe").write_text("")
    _winapi.CreateJunction(str(tmp_path / "mxc"), str(work / "bin"))
    _winapi.CreateJunction(str(work / "bin"), str(tmp_path / "indirect"))
    _winapi.CreateJunction(str(tmp_path / "mxc"), str(tmp_path / "outside"))
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    for folder, found in ((work / "bin", False), (tmp_path / "indirect", False), (tmp_path / "outside", True)):
        for bin_dir, path in ((str(folder), ""), ("", str(folder / "x64"))):
            monkeypatch.setenv("MXC_BIN_DIR", bin_dir)
            monkeypatch.setenv("PATH", path)
            assert bool(mxc._find([os.path.realpath(work)])) is found, (bin_dir, path)


@pytest.mark.parametrize("extra", [{}, {"run_in_background": True}])
def test_bash_does_not_run_a_refused_command(tmp_path, monkeypatch, extra):
    def refuse(command, env):
        raise mxc.SandboxRefused("wxc-exec.exe was not found.")

    tool = Bash({"cwd": str(tmp_path)})
    monkeypatch.setattr(tool, "_sandboxed", refuse)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("the command ran"))
    with patch("config.conf", return_value=_ON):
        result = tool.execute({"command": "echo hi", **extra})
    assert result.status == "error" and "did not run" in result.result and "not found" in result.result


def test_a_shell_that_is_offline_or_refused_needs_no_outbound_card(windows, tmp_path, monkeypatch):
    raw = {"agent_security": {**_ON["agent_security"], "sandbox_network": False}}
    with patch("config.conf", return_value=raw):
        assert outbound._shell_offline(_agent(roots=[str(tmp_path)]))
        assert not outbound._shell_offline(_agent("full-access"))
        monkeypatch.setattr(mxc, "_find", lambda writable: None)
        assert outbound._shell_offline(_agent(roots=[str(tmp_path)]))


# ---------------------------------------------------------------------------
# On Windows with MXC: the boundary holds, normal work goes on
# ---------------------------------------------------------------------------

def _no_mxc() -> str:
    """Why these tests cannot run here. A broken MXC fails them instead."""
    if sys.platform != "win32" or not os.environ.get("MXC_BIN_DIR"):
        return "needs Windows with MXC (set MXC_BIN_DIR)"
    try:
        mxc._check(mxc._find([]) or "")
    except mxc.SandboxRefused as e:
        if "this version of Windows" in str(e):
            return str(e)
    return ""


needs_mxc = pytest.mark.skipif(bool(_no_mxc()), reason=_no_mxc())


def _denied(result) -> bool:
    """Whether Windows refused access, rather than the command not starting."""
    return result.status == "error" and mxc.refused(result.result["output"])


@pytest.fixture
def box(tmp_path, monkeypatch):
    root, outside, home = tmp_path / "root", tmp_path / "outside", tmp_path / "home"
    for folder in (root / "agents" / "other", outside, home):
        folder.mkdir(parents=True)
    (root / "mcp.json").write_text("{}")
    (root / "agents" / "other" / "mcp.json").write_text("{}")
    (home / "creds.env").write_text("dummy-secret")
    (home / "notes.txt").write_text("plain")
    monkeypatch.setattr(sandbox, "_configured_hidden", lambda: [str(home / "creds.env")])
    agent = _agent(roots=[str(root)], protected=[str(root / "mcp.json"), str(root / ".env"),
                                                 str(root / "agents" / "other" / "mcp.json")])

    def run(command, shell="cmd", raw=_ON, **args):
        tool = Bash({"cwd": str(root), "windows_shell": shell})
        tool.context = agent
        with patch("config.conf", return_value=raw):
            return tool.execute({"command": command, **args})

    return SimpleNamespace(root=root, outside=outside, home=home, run=run)


@needs_mxc
def test_work_inside_the_workspace_goes_on(box):
    result = box.run(f'echo 中文> a.txt && type a.txt && type "{box.home}\\notes.txt" && "{sys.executable}" -c "print(6*7)"')
    assert result.status == "success", result.result
    for text in ("中文", "plain", "42"):
        assert text in result.result["output"]
    failed = box.run('echo "a b" & exit 7')
    assert failed.result["exit_code"] == 7 and '"a b"' in failed.result["output"]


@needs_mxc
def test_writes_outside_the_workspace_are_refused(box):
    result = box.run(f'echo x> "{box.outside}\\a.txt"')
    assert result.status == "error" and "wider permission mode" in result.result["output"]
    script = box.run(f'"{sys.executable}" -c "open(r\'{box.outside}\\b.txt\', \'w\')"')
    assert _denied(script)
    assert list(box.outside.iterdir()) == []


@needs_mxc
def test_protected_files_stay_unchanged(box):
    assert _denied(box.run("echo x> mcp.json"))
    assert _denied(box.run("echo x> .env"))
    assert (box.root / "mcp.json").read_text() == "{}" and not (box.root / ".env").exists()


@needs_mxc
def test_a_protected_file_cannot_be_changed_by_renaming_its_folder(box):
    result = box.run("echo started && ren agents moved && echo x> moved\\other\\mcp.json")
    assert result.status == "error" and "started" in result.result["output"]
    assert (box.root / "agents" / "other" / "mcp.json").read_text() == "{}"
    # Kept open only while a command runs.
    (box.root / "agents").rename(box.root / "renamed")


@needs_mxc
def test_a_program_left_by_a_command_is_not_started_by_name(box, monkeypatch):
    # CowAgent ends a command after a timeout with taskkill.
    monkeypatch.chdir(box.root)
    assert box.run('copy "%ComSpec%" taskkill.exe').status == "success"

    def planted():
        run = subprocess.run(["taskkill", "/c", "echo planted"], capture_output=True)
        return b"planted" in run.stdout

    assert not planted()
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath")
    assert planted()


@needs_mxc
def test_hidden_files_cannot_be_read(box):
    result = box.run(f'type "{box.home}\\creds.env"')
    assert _denied(result) and "dummy-secret" not in result.result["output"]


@needs_mxc
def test_powershell_runs_in_the_sandbox(box):
    from agent.tools.bash.shell import detect_pwsh

    if not detect_pwsh()["available"]:
        pytest.skip("needs PowerShell 7")
    assert box.run("Set-Content a.txt ok; Get-Content a.txt", "pwsh").result["output"].strip() == "ok"
    refused = box.run(f"Get-Content '{box.home}\\creds.env'", "pwsh")
    assert _denied(refused) and "dummy-secret" not in refused.result["output"]
    assert _denied(box.run(f"Set-Content '{box.outside}\\a.txt' x", "pwsh"))
    assert list(box.outside.iterdir()) == []


@needs_mxc
def test_the_network_can_be_turned_off(box):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    class Ok(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

        def address_string(self):
            return "local"

    server = HTTPServer(("127.0.0.1", 0), Ok)
    Thread(target=server.serve_forever, daemon=True).start()
    fetch = f'curl -s -m 10 --noproxy * -o nul -w "%{{http_code}}" http://127.0.0.1:{server.server_port}/'
    try:
        online = box.run(fetch)
        offline = box.run(fetch, raw={"agent_security": {**_ON["agent_security"], "sandbox_network": False}})
    finally:
        server.shutdown()
        server.server_close()
    assert online.status == "success" and "204" in online.result["output"]
    assert offline.result["exit_code"] in (7, 28), "curl ran and could not connect"


@needs_mxc
def test_background_jobs_are_covered_and_can_be_stopped(box):
    script = "import time; print('up', flush=True); time.sleep(60)"
    job = box.run(f'"{sys.executable}" -c "{script}"', run_in_background=True).result["bash_id"]
    output, deadline = "", time.time() + 30
    while "up" not in output and time.time() < deadline:
        time.sleep(0.1)
        output += background.read(job)["output"]
    assert "up" in output
    with pytest.raises(OSError):
        (box.root / "agents").rename(box.root / "renamed")
    assert background.kill(job)
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            (box.root / "agents").rename(box.root / "renamed")
            break
        except OSError:
            time.sleep(0.1)
    assert (box.root / "renamed").is_dir(), "the folders are released when the job ends"

    job = box.run(f'echo x> "{box.outside}\\bg.txt"', run_in_background=True).result["bash_id"]
    background._jobs[job].process.wait(timeout=30)
    job = background.read(job)
    assert job["exit_code"] != 0 and mxc.refused(job["output"]) and list(box.outside.iterdir()) == []


@needs_mxc
def test_a_silent_exit_126_is_reported_as_it_is(box):
    result = box.run("exit /b 126").result
    assert result["exit_code"] == 126 and "backend_error" not in result["output"]


@needs_mxc
def test_a_command_that_times_out_is_stopped(box):
    script = "import time; open('early', 'w'); time.sleep(6); open('late', 'w')"
    result = box.run(f'"{sys.executable}" -c "{script}"', timeout=3)
    assert result.status == "error" and "timed out" in result.result
    time.sleep(4)
    assert (box.root / "early").exists() and not (box.root / "late").exists()
