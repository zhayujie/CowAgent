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
    agent = _agent(roots=[str(root)], protected=[str(secret), "/nonexistent/missing"])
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
    assert "/nonexistent/missing" not in argv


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

def _without_code_page(command: str) -> str:
    """Drop the UTF-8 code page prefix cmd.exe needs on Windows."""
    lowered = command.lower()
    return command.split("& ", 1)[1] if lowered.startswith(("chcp ", '"chcp ')) and "& " in command else command


def test_bash_runs_commands_unchanged_when_off(tmp_path, monkeypatch):
    tool = Bash({"cwd": str(tmp_path)})
    tool.context = _agent(roots=[str(tmp_path)])
    seen = []
    monkeypatch.setattr(tool, "_run_streaming",
                        lambda command, *a: seen.append(command) or SimpleNamespace(returncode=0, stdout="ok", stderr=""))
    with patch("config.conf", return_value={}):
        tool.execute({"command": "echo ok"})
    assert [_without_code_page(command) for command in seen] == ["echo ok"]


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


# ---------------------------------------------------------------------------
# Hidden paths: credentials stay out of reach of sandboxed commands
# ---------------------------------------------------------------------------

def _bwrap_usable() -> bool:
    import shutil
    import subprocess

    bwrap = shutil.which("bwrap")
    if not sys.platform.startswith("linux") or not bwrap:
        return False
    probe = subprocess.run([bwrap, *sandbox._BWRAP_BASE, "--", "/bin/true"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return probe.returncode == 0


linux_bwrap = pytest.mark.skipif(not _bwrap_usable(), reason="needs Linux with a working bwrap")


def test_credential_paths_are_what_the_file_tools_refuse():
    from agent.tools.utils.credentials import credential_paths, is_credential_path

    paths = credential_paths()
    assert paths, "the credential file and the device directories"
    for path in paths:
        assert is_credential_path(path)
    assert is_credential_path(os.path.join(paths[-1], "session.key"))


def test_hidden_paths_setting_accepts_a_list_of_strings_only():
    from agent.security.settings import security_settings

    for raw, expected in (
        (["~/.ssh", "~/.aws"], ["~/.ssh", "~/.aws"]),
        ("~/.ssh", []),
        (["~/.ssh", 1], []),
        (None, []),
    ):
        with patch("config.conf", return_value={"agent_security": {"sandbox_hidden_paths": raw}}):
            assert security_settings()["sandbox_hidden_paths"] == expected


def test_hidden_paths_skip_missing_nested_and_working_directories(tmp_path, monkeypatch):
    home, work = tmp_path / "home", tmp_path / "home" / "work"
    secrets, nested = home / ".secrets", home / ".secrets" / "inner"
    nested.mkdir(parents=True)
    work.mkdir()
    listed = [str(nested), str(secrets), str(home / "missing"), str(home), str(work)]
    monkeypatch.setattr(sandbox, "_configured_hidden", lambda: listed)
    with patch.object(sandbox.logger, "warning") as warn:
        hidden = sandbox.hidden_paths([str(work)])
    assert hidden == [os.path.realpath(secrets)]
    assert warn.call_count == 2, "hiding the home or the work directory itself is refused and logged"


def test_bwrap_binds_placeholders_over_hidden_paths_last(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    protected = root / "mcp.json"
    protected.write_text("{}")
    key_file, key_dir = tmp_path / "creds.env", tmp_path / "device"
    key_file.write_text("K=v")
    key_dir.mkdir()
    args = sandbox.bwrap_args([str(root)], [str(protected)], True, str(root), [str(key_file), str(key_dir)])

    holder, file, folder = sandbox._placeholders()
    if sys.platform != "win32":
        assert os.stat(file).st_mode & 0o777 == 0 and os.stat(folder).st_mode & 0o777 == 0
    file_at = args.index(str(key_file)) - 2
    dir_at = args.index(str(key_dir)) - 2
    assert args[file_at:file_at + 3] == ["--ro-bind", file, str(key_file)]
    assert args[dir_at:dir_at + 3] == ["--ro-bind", folder, str(key_dir)]
    assert file_at > args.index(str(protected)), "hidden paths come after the protected files"
    assert args[dir_at + 3:dir_at + 6] == ["--ro-bind", holder, holder], "the placeholders cannot be changed"


def test_bwrap_without_hidden_paths_is_unchanged(tmp_path):
    assert sandbox.bwrap_args([str(tmp_path)], [], True, None) == \
        [*sandbox._BWRAP_BASE, "--bind", str(tmp_path), str(tmp_path)]


def test_seatbelt_profile_denies_hidden_paths():
    profile = sandbox.seatbelt_profile(["/w"], [], network=False, hidden=["/h/.env", '/h/a"b'])
    assert '(deny file-read* file-write* (subpath "/h/.env") (subpath "/h/a\\"b"))' in profile
    assert profile.index("(deny file-read*") > profile.index("(allow file-write*")
    assert "file-read*" not in sandbox.seatbelt_profile(["/w"], [], network=True)


def test_wrap_hides_credentials_and_listed_paths(tmp_path, monkeypatch):
    root, creds, ssh = tmp_path / "root", tmp_path / "creds.env", tmp_path / "ssh"
    root.mkdir()
    ssh.mkdir()
    creds.write_text("K=v")
    monkeypatch.setattr("agent.tools.utils.credentials.credential_paths", lambda: [str(creds)])
    raw = {"agent_security": {"sandbox": True, "sandbox_hidden_paths": [str(ssh)]}}
    ok = SimpleNamespace(returncode=0, stderr=b"")
    with patch.object(sandbox.shutil, "which", return_value="/usr/bin/bwrap"), \
            patch.object(sandbox.subprocess, "run", return_value=ok):
        argv = _wrap(raw, agent=_agent(roots=[str(root)]), platform="linux")
    assert os.path.realpath(creds) in argv and os.path.realpath(ssh) in argv


def _refusal_box(tmp_path, monkeypatch):
    cow, project = tmp_path / ".cow", tmp_path / "project"
    (cow / "device").mkdir(parents=True)
    (cow / ".env").write_text("K=v")
    project.mkdir()
    try:
        (project / "link.env").symlink_to(cow / ".env")
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")
    monkeypatch.setattr(sandbox, "_configured_hidden", lambda: [str(cow / ".env"), str(cow / "device")])
    return cow, project


def test_refusal_naming_a_hidden_path_is_recognized(tmp_path, monkeypatch):
    cow, project = _refusal_box(tmp_path, monkeypatch)
    assert sandbox.mentions_hidden(f"cat: {cow}/.env: Operation not permitted", str(project))
    assert sandbox.mentions_hidden(f"ls: cannot open directory '{cow}/device': Permission denied", str(project))
    assert sandbox.mentions_hidden("cat: .env: Permission denied", str(cow))
    assert sandbox.mentions_hidden("cat: link.env: Operation not permitted", str(project))


def test_refusal_of_a_similar_name_is_not_a_hidden_path(tmp_path, monkeypatch):
    _, project = _refusal_box(tmp_path, monkeypatch)
    for line in (
        "/bin/sh: .env: Operation not permitted",
        "cp: ./project/.env.example: Permission denied",
        "ls: /sys/devices/virtual: Permission denied",
        "mkdir: /usr/local/device-tools: Permission denied",
        "cat: notes.txt: Permission denied",
        "Permission denied",
    ):
        assert not sandbox.mentions_hidden(line, str(project)), line
    assert not sandbox.mentions_hidden(f"wrote {tmp_path}/.cow/.env", str(project))


def _refused_bash(monkeypatch, cwd, stderr):
    tool = Bash({"cwd": str(cwd)})
    tool.context = _agent(roots=[str(cwd)])
    monkeypatch.setattr(tool, "_sandboxed", lambda command, env: ["sandboxed", command])
    monkeypatch.setattr(tool, "_run_streaming", lambda *a: SimpleNamespace(returncode=1, stdout="", stderr=stderr))
    return tool.execute({"command": "true"})


def test_bash_explains_a_hidden_path_refusal(tmp_path, monkeypatch):
    cow, _ = _refusal_box(tmp_path, monkeypatch)
    result = _refused_bash(monkeypatch, cow, "cat: .env: Permission denied")
    assert result.status == "error"
    assert "env_config" in result.result["output"]
    assert "wider permission mode" not in result.result["output"]


def test_bash_keeps_the_write_boundary_hint_for_a_project_env(tmp_path, monkeypatch):
    _, project = _refusal_box(tmp_path, monkeypatch)
    result = _refused_bash(monkeypatch, project, "/bin/sh: .env: Operation not permitted")
    assert "wider permission mode" in result.result["output"]
    assert "env_config" not in result.result["output"]


def _hidden_box(tmp_path, monkeypatch):
    root, home = tmp_path / "root", tmp_path / "home"
    root.mkdir()
    (home / "device" / "inst").mkdir(parents=True)
    (home / "ssh").mkdir()
    (home / "creds.env").write_text("DEMO_API_KEY=sk-demo-0000\n")
    (home / "device" / "inst" / "console.key").write_text("device-key\n")
    (home / "ssh" / "id_ed25519").write_text("PRIVATE\n")
    (home / "notes.txt").write_text("plain\n")
    try:
        (root / "link.env").symlink_to(home / "creds.env")
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")
    monkeypatch.setattr(sandbox, "_temp_dirs", lambda: [])
    monkeypatch.setattr("agent.tools.utils.credentials.credential_paths",
                        lambda: [str(home / "creds.env"), str(home / "device")])
    # Let the commands past the check on their text, to reach the sandbox itself.
    monkeypatch.setattr("agent.tools.bash.bash.names_credential_path", lambda command, cwd: False)
    tool = Bash({"cwd": str(root)})
    tool.context = _agent(roots=[str(root)])
    raw = {"agent_security": {"sandbox": True, "sandbox_hidden_paths": [str(home / "ssh")]}}
    return tool, root, home, raw


@linux_bwrap
def test_bash_sandbox_hides_credential_files(tmp_path, monkeypatch):
    tool, root, home, raw = _hidden_box(tmp_path, monkeypatch)
    with patch("config.conf", return_value=raw):
        refused = [tool.execute({"command": c}) for c in (
            f"cat {home}/creds.env",
            f"cd {home} && cat creds.env",
            "cat link.env",
            f"ls {home}/device",
            f"cat {home}/device/inst/console.key",
            f"cat {home}/ssh/id_ed25519",
        )]
        overwrite = tool.execute({"command": f"echo x > {home}/creds.env"})
        plain = tool.execute({"command": f"cat {home}/notes.txt && echo ok > inside.txt"})
    for result in refused:
        assert result.status == "error" and "Permission denied" in result.result["output"]
        assert "sk-demo" not in result.result["output"] and "PRIVATE" not in result.result["output"]
    assert "env_config" in refused[0].result["output"]
    assert overwrite.status == "error" and "sk-demo" in (home / "creds.env").read_text()
    assert plain.status == "success" and "plain" in plain.result["output"]
    assert (root / "inside.txt").exists()


@linux_bwrap
def test_bash_sandbox_off_reads_as_before(tmp_path, monkeypatch):
    tool, _, home, _ = _hidden_box(tmp_path, monkeypatch)
    with patch("config.conf", return_value={}):
        result = tool.execute({"command": f"cat {home}/device/inst/console.key"})
    assert result.status == "success" and "device-key" in result.result["output"]
