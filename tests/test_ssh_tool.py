"""The ssh tool, run against a stand-in for the ssh client.

The stand-in hands the remote command line to a local shell the way sshd hands
it to the login shell, so quoting and the remote scripts are exercised for real.
"""

import json
import os
import shutil
import stat
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import config
from agent.permission import FULL_ACCESS, READ_ONLY, WORKSPACE_WRITE, check_tool_call
from agent.protocol.agent_stream import build_tools_schema
from agent.security import outbound
from agent.tools.ssh import SSH, audit, hosts as ssh_hosts, transport
from agent.tools.ssh import ssh_tool
from common import state_dir
from common.runtime_identity import identity_scope

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in ssh client is a shell script")

FAKE_SSH = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_SSH_LOG"
for last; do :; done
[ -z "$FAKE_SSH_FAIL" ] || { echo "$FAKE_SSH_FAIL" >&2; exit 255; }
cd "$FAKE_REMOTE" || exit 255
export HOME="$FAKE_REMOTE"
echo "Welcome from .bashrc"
exec sh -c "$last"
"""


@pytest.fixture
def remote(tmp_path, monkeypatch):
    """The home directory of the "remote" host."""
    home = tmp_path / "remote"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    client = bin_dir / "ssh"
    client.write_text(FAKE_SSH)
    client.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_REMOTE", str(home))
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "argv"))
    monkeypatch.delenv("FAKE_SSH_FAIL", raising=False)
    monkeypatch.setattr(state_dir, "shared_root", lambda: tmp_path / "state")
    return home


@pytest.fixture
def configure(monkeypatch):
    def _set(*entries):
        monkeypatch.setitem(config.conf(), "tools", {"ssh": {"hosts": list(entries)}})
    return _set


def _tool(turn=None, mode=FULL_ACCESS):
    tool = SSH()
    turn = {"channel_type": "web"} if turn is None else turn
    tool.context = SimpleNamespace(_current_context=turn, effective_permission_mode=lambda: mode)
    return tool


def _call(action, tool=None, host="web", **args):
    return (tool or _tool()).execute_tool({"host": host, "action": action, **args})


def _audit(tmp_path):
    lines = (tmp_path / "state" / "system" / "ssh_audit.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


FULL = {"name": "web", "access": "full-access"}


# -- hosts --------------------------------------------------------------------

def test_not_offered_until_a_host_is_configured(configure):
    configure()
    assert not _tool().is_available()
    configure("web")
    assert _tool().is_available()


def test_a_host_is_read_only_unless_it_says_otherwise(configure):
    configure("a", {"name": "b"}, {"name": "c", "access": "full-access"})
    assert [h.read_only for h in ssh_hosts.visible_hosts()] == [True, True, False]


@pytest.mark.parametrize("entry", [
    "-oProxyCommand=id", {"name": "web", "target": "-oProxyCommand=id"}, "a b", "", 7, {}, {"name": "web\n"},
    {"name": "web", "access": "full"}, {"name": "web", "agents": "ops"}, {"name": "web", "workdir": 3},
])
def test_an_entry_that_cannot_be_read_is_left_out(configure, entry):
    configure(entry, "ok")
    assert [h.name for h in ssh_hosts.visible_hosts()] == ["ok"]


def test_a_repeated_name_keeps_the_first_entry(configure):
    configure("web", FULL)
    assert [h.read_only for h in ssh_hosts.visible_hosts()] == [True]


def test_a_host_can_be_limited_to_some_agents(configure):
    configure("all", {"name": "ops-only", "agents": ["ops"]}, {"name": "main", "agents": ["default"]},
              {"name": "nobody", "agents": []})
    assert [h.name for h in ssh_hosts.visible_hosts()] == ["all", "main"]
    with identity_scope(agent_id="ops"):
        assert [h.name for h in ssh_hosts.visible_hosts()] == ["all", "ops-only"]
        assert _call("exec", host="main", command="id").status == "error"


def test_the_model_sees_the_hosts_and_their_access(configure):
    configure({**FULL, "description": "nginx"}, "db")
    schema = build_tools_schema([_tool()])[0]["input_schema"]["properties"]["host"]
    assert schema["enum"] == ["web", "db"]
    assert "web (full-access): nginx; db (read-only)" in schema["description"]
    assert "enum" not in SSH.params["properties"]["host"]


def test_a_host_taken_out_stops_working_in_a_running_conversation(configure, remote):
    configure(FULL)
    tool = _tool()
    assert _call("exec", tool, command="true").status == "success"
    configure("db")
    result = _call("exec", tool, command="true")
    assert result.status == "error" and "Available: db" in result.result


# -- who ----------------------------------------------------------------------

@pytest.mark.parametrize("turn", [
    {"channel_type": "feishu", "access": SimpleNamespace(role="member")},
    {"is_scheduled_task": True},
    {},
])
def test_only_the_owner_gets_it(configure, remote, turn):
    configure(FULL)
    tool = _tool(turn)
    assert not tool.is_available()
    assert _call("exec", tool, command="touch made").status == "error"
    assert not (remote / "made").exists()


def test_a_sub_agent_does_not_get_it(configure, remote):
    configure(FULL)
    tool = _tool()
    tool.context = SimpleNamespace(effective_permission_mode=lambda: FULL_ACCESS)
    assert not tool.is_available()
    assert _call("exec", tool, command="touch made").status == "error"
    assert not (remote / "made").exists()


# -- exec ---------------------------------------------------------------------

def test_exec_runs_the_command_as_written(configure, remote):
    configure(FULL)
    result = _call("exec", command="x='a  b'; echo \"$x\" '$x' $HOME\necho second >&2")
    assert result.status == "success"
    assert result.result["output"] == f"a  b $x {remote}\n[stderr]\nsecond"


def test_exec_starts_in_the_workdir(configure, remote):
    (remote / "my app").mkdir()
    configure({**FULL, "workdir": "~/my app"})
    assert _call("exec", command="pwd").result["output"] == str(remote / "my app")


def test_a_missing_workdir_is_not_mistaken_for_no_matches(configure, remote):
    configure({**FULL, "workdir": "/no/such/dir"})
    assert _call("exec", command="grep x y").status == "error"


def test_exit_codes(configure, remote):
    configure(FULL)
    failed = _call("exec", command="echo out; exit 3")
    assert failed.status == "error" and "out" in failed.result and "code 3" in failed.result
    (remote / "f").write_text("a\n")
    assert _call("exec", command="grep nothing f").status == "success"


def test_long_output_keeps_its_end(configure, remote):
    configure(FULL)
    output = _call("exec", command="seq 1 400000").result["output"]
    assert output.startswith("[Only the end") and output.endswith("\n400000")
    assert len(output) < 60_000


def test_a_catastrophic_command_does_not_run(configure, remote):
    configure(FULL)
    assert "Safety Warning" in _call("exec", command="rm -rf /").result


def test_timeout_reports_what_was_printed(configure, remote):
    configure(FULL)
    started = time.monotonic()
    result = _call("exec", command="echo begun; sleep 30", timeout=1)
    assert time.monotonic() - started < 10
    assert "Timed out after 1 seconds" in result.result and "begun" in result.result


def test_stop_ends_the_call(configure, remote):
    configure(FULL)
    tool = _tool()
    tool.cancel_event = threading.Event()
    threading.Timer(0.5, tool.cancel_event.set).start()
    started = time.monotonic()
    assert "Stopped by the user" in _call("exec", tool, command="sleep 30").result
    assert time.monotonic() - started < 10


def test_progress_is_reported_without_the_login_banner(configure, remote):
    configure(FULL)
    tool = _tool()
    seen = []
    tool.progress_callback = seen.append
    _call("exec", tool, command="echo working; sleep 1.5")
    assert seen == ["working\n"]


# -- connection ---------------------------------------------------------------

def test_the_client_may_not_ask_forward_or_trust_new_hosts(configure, remote, tmp_path):
    configure({**FULL, "target": "deploy@10.0.0.5"})
    _call("exec", command="true")
    argv = (tmp_path / "argv").read_text().splitlines()
    for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "ForwardAgent=no", "ClearAllForwardings=yes"):
        assert argv[argv.index(option) - 1] == "-o"
    assert argv[argv.index("--") + 1] == "deploy@10.0.0.5"


@pytest.mark.parametrize("reason, advice", [
    ("Host key verification failed.", "check the key"),
    ("deploy@web: Permission denied (publickey).", "Do not ask for the password"),
])
def test_a_failed_connection_says_what_to_do(configure, remote, monkeypatch, reason, advice):
    configure(FULL)
    monkeypatch.setenv("FAKE_SSH_FAIL", reason)
    result = _call("exec", command="true")
    assert reason in result.result and advice in result.result


def test_no_ssh_client(configure, remote, monkeypatch):
    configure(FULL)
    monkeypatch.setenv("PATH", "/nonexistent")
    assert "not installed" in _call("exec", command="true").result


# -- read ---------------------------------------------------------------------

def test_read_pages_through_a_file(configure, remote):
    configure("web")
    (remote / "log").write_text("".join(f"line {i}\n" for i in range(1, 11)))
    first = _call("read", path="log", limit=4).result
    assert first["content"] == "line 1\nline 2\nline 3\nline 4\n" and "offset=5" in first["note"]
    last = _call("read", path="~/log", offset=9, limit=4).result
    assert last["content"] == "line 9\nline 10\n" and "note" not in last
    assert _call("read", path="log", offset=-2).result["content"] == "line 9\nline 10\n"


def test_read_stops_at_the_size_limit_on_a_whole_line(configure, remote):
    configure("web")
    text = "".join(f"{i:05d} {'é' * 40}\n" for i in range(1, 1500))
    (remote / "big").write_text(text, encoding="utf-8")
    first = _call("read", path="big").result
    assert text.startswith(first["content"]) and first["content"].endswith("\n")
    following = first["content"].count("\n") + 1
    assert f"offset={following}." in first["note"]
    assert _call("read", path="big", offset=following).result["content"].startswith(f"{following:05d}")
    end = _call("read", path="big", offset=-1500).result
    assert text.endswith(end["content"]) and end["content"][5] == " " and "missing" in end["note"]


@pytest.mark.parametrize("name, error", [("dir", "is a directory"), ("none", "no such"), ("bin", "binary")])
def test_read_refuses_what_is_not_a_text_file(configure, remote, name, error):
    configure("web")
    (remote / "dir").mkdir()
    (remote / "bin").write_bytes(b"\x7fELF\0\0")
    assert error in _call("read", path=name).result


# -- write and edit -----------------------------------------------------------

@pytest.mark.parametrize("name", ["plain.txt", "new dir/it's $(id).txt", "-n"])
def test_write_creates_the_file_as_named(configure, remote, name):
    configure(FULL)
    content = "héllo 'quoted' $HOME\n\n"
    assert _call("write", path=name, content=content).status == "success"
    assert (remote / name).read_text(encoding="utf-8") == content


def test_write_keeps_mode_and_link(configure, remote):
    configure(FULL)
    (remote / "real").write_text("old")
    (remote / "real").chmod(0o640)
    (remote / "link").symlink_to("real")
    _call("write", path="link", content="new")
    assert (remote / "link").is_symlink() and (remote / "real").read_text() == "new"
    assert stat.S_IMODE((remote / "real").stat().st_mode) == 0o640


def test_an_upload_cut_short_leaves_the_file_alone(configure, remote):
    (remote / "f").write_text("old")
    done = transport.run("web", ssh_tool._SAVE, ("", "f", "100", ""), stdin=b"only a part")
    assert done.returncode != 0 and b"cut short" in done.stderr
    assert (remote / "f").read_text() == "old"


def test_edit_replaces_one_place_and_nothing_else(configure, remote):
    configure(FULL)
    (remote / "conf").write_bytes(b"listen 80;\r\nroot /a;\r\nlast")
    result = _call("edit", path="conf", oldText="listen 80;\nroot", newText="listen 81;\nroot")
    assert result.status == "success" and "+listen 81;" in result.result["diff"]
    assert (remote / "conf").read_bytes() == b"listen 81;\r\nroot /a;\r\nlast"


@pytest.mark.parametrize("content, old, error", [
    (b"a a", "a", "2 times"), (b"a", "b", "not found"), (b"caf\xe9 a", "a", "not UTF-8"), (b"a", "", "needs oldText"),
])
def test_edit_refuses_an_unclear_change(configure, remote, content, old, error):
    configure(FULL)
    (remote / "f").write_bytes(content)
    assert error in _call("edit", path="f", oldText=old, newText="x").result
    assert (remote / "f").read_bytes() == content


def test_edit_does_not_overwrite_a_change_made_meanwhile(configure, remote, monkeypatch):
    configure(FULL)
    (remote / "f").write_text("one\n")
    save = SSH._save

    def late(self, *args):
        (remote / "f").write_text("one\nsomeone else's\n")
        return save(self, *args)

    monkeypatch.setattr(SSH, "_save", late)
    assert "changed on the host" in _call("edit", path="f", oldText="one", newText="two").result
    assert (remote / "f").read_text() == "one\nsomeone else's\n"


# -- limits -------------------------------------------------------------------

def test_a_read_only_host_refuses_changes(configure, remote):
    configure("web")
    (remote / "f").write_text("a\n")
    assert _call("exec", command="cat f | grep a").result["output"] == "a"
    for call in (
        _call("exec", command="rm f"), _call("exec", command="echo b > f"), _call("exec", command="sudo cat f"),
        _call("write", path="f", content="b"), _call("edit", path="f", oldText="a", newText="b"),
    ):
        assert call.status == "error" and "read-only" in call.result
    assert (remote / "f").read_text() == "a\n"


def test_the_session_mode_also_applies():
    def allowed(mode, **args):
        return check_tool_call(mode, "ssh", {"host": "web", **args}).allowed

    assert allowed(READ_ONLY, action="exec", command="tail -n 5 /var/log/syslog")
    assert allowed(READ_ONLY, action="read", path="/etc/hosts")
    assert not allowed(READ_ONLY, action="exec", command="systemctl restart nginx")
    assert not allowed(READ_ONLY, action="write", path="f", content="")
    assert not allowed(READ_ONLY, action="Exec", command="rm f")
    assert allowed(WORKSPACE_WRITE, action="exec", command="systemctl restart nginx")


def test_git_is_hardened_where_only_reading_is_allowed(configure, remote):
    configure(FULL)
    command = "echo $GIT_CONFIG_KEY_0"
    assert _call("exec", _tool(mode=READ_ONLY), command=command).result["output"] == "safe.bareRepository"
    assert _call("exec", command=command).result["output"] == "(no output)"


def test_changes_after_external_content_wait_for_the_user():
    assert outbound.sends_out(SSH(), "ssh", {"action": "write", "path": "f"})
    assert outbound.sends_out(SSH(), "ssh", {"action": "exec", "command": "make deploy"})
    assert not outbound.sends_out(SSH(), "ssh", {"action": "exec", "command": "uptime"})
    assert not outbound.sends_out(SSH(), "ssh", {"action": "read", "path": "f"})


# -- audit --------------------------------------------------------------------

def test_every_call_is_recorded_without_its_content(configure, remote, tmp_path):
    configure(FULL, "db")
    with identity_scope(agent_id="ops", session_id="s1"):
        configure({**FULL, "agents": ["ops"]}, "db")
        _call("write", path="f", content="top secret")
        _call("exec", command="exit 4")
        _call("exec", host="db", command="rm f")
    entries = _audit(tmp_path)
    assert [(e["host"], e["action"], e["target"], e["outcome"], e["exit_code"]) for e in entries] == [
        ("web", "write", "f", "ok", 0), ("web", "exec", "exit 4", "failed", 4), ("db", "exec", "rm f", "refused", None),
    ]
    assert {(e["agent"], e["session"]) for e in entries} == {("ops", "s1")}
    path = tmp_path / "state" / "system" / "ssh_audit.jsonl"
    assert "top secret" not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_the_audit_log_rotates(remote, tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "MAX_BYTES", 400)
    for i in range(5):
        audit.record("web", "exec", f"echo {i}", "ok", 0.1, 0)
    assert (tmp_path / "state" / "system" / "ssh_audit.jsonl.1").exists()
    assert _audit(tmp_path)[-1]["target"] == "echo 4"


def test_an_audit_failure_does_not_lose_the_result(configure, remote, tmp_path):
    configure(FULL)
    (tmp_path / "state").write_text("in the way")
    assert _call("exec", command="echo done").result["output"] == "done"


def test_a_session_may_not_rewrite_the_audit_log(remote, tmp_path):
    from agent.protocol.agent import Agent

    agent = Agent(system_prompt="", description="", model=None, tools=[], workspace_dir=str(tmp_path))
    path = str(tmp_path / "state" / "system" / "ssh_audit.jsonl")
    assert not check_tool_call(WORKSPACE_WRITE, "write", {"path": path}, cwd=str(tmp_path),
                               protected_paths=agent.protected_paths()).allowed


def test_dash_runs_the_scripts_too(configure, remote, tmp_path, monkeypatch):
    dash = shutil.which("dash")
    if not dash:
        pytest.skip("no dash")
    (tmp_path / "bin" / "sh").symlink_to(dash)
    configure(FULL)
    assert _call("write", path="a/b", content="x\n").status == "success"
    assert _call("edit", path="a/b", oldText="x", newText="y").status == "success"
    assert _call("read", path="a/b").result["content"] == "y\n"
