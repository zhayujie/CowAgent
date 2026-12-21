"""A command that runs into its timeout must still report what it printed.

The timeout discarded everything the command had written, so the model saw only
"Command timed out after N seconds": not the prompt a command was waiting on,
nor the build step it had reached.
"""
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from agent.tools.bash.bash import Bash
from agent.tools.bash.decode import decode_output
from agent.tools.utils.truncate import DEFAULT_MAX_LINES

TIMED_OUT = "Error: Command timed out after 2 seconds"
posix_only = pytest.mark.skipif(Bash._IS_WIN, reason="POSIX shell command")


@pytest.fixture
def tool(tmp_path, monkeypatch):
    original = tempfile.NamedTemporaryFile
    monkeypatch.setattr(
        tempfile, "NamedTemporaryFile",
        lambda *args, **kwargs: original(*args, **{**kwargs, "dir": str(tmp_path)}),
    )
    return Bash({"cwd": str(tmp_path)})


def _print_then_hang(tool, statements):
    """Run ``statements`` with raw ``out``/``err`` writers, then sleep past the timeout."""
    script = (
        "import os,time; out=lambda b: [b:=b[os.write(1,b):] for _ in iter(lambda: len(b), 0)]; "
        f"err=lambda b: os.write(2,b); {statements}; time.sleep(30)"
    )
    argv = [sys.executable, "-c", script]
    command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
    result = tool.execute({"command": command, "timeout": 2})
    assert result.status == "error"
    return result.result


def test_timeout_reports_stdout_and_stderr(tool):
    text = _print_then_hang(tool, "out(b'step 1 done'); err(b'waiting for lock')")

    assert text == f"{TIMED_OUT}\n\nOutput before the timeout:\nstep 1 done\nwaiting for lock"


def test_timeout_without_output_keeps_the_short_message(tool):
    assert _print_then_hang(tool, "pass") == TIMED_OUT


def test_timeout_output_follows_the_usual_limits(tool, tmp_path):
    total = DEFAULT_MAX_LINES + 50
    text = _print_then_hang(tool, f"out(b'\\n'.join(b'row-%d' % i for i in range({total})))")

    log, = tmp_path.glob("bash-*.log")
    assert text.startswith(f"{TIMED_OUT}\n\nOutput before the timeout:\nrow-50\n")
    assert text.endswith(f"row-{total - 1}\n\n[Showing lines 51-{total} of {total}. Full output: {log}]")
    assert log.read_text(encoding="utf-8").startswith("row-0\n")


def test_timeout_output_is_masked_like_the_progress(tool, tmp_path, monkeypatch):
    env_file = tmp_path / "dotenv"
    env_file.write_text("SERVICE_KEY=abcdef-123456\n", encoding="utf-8")
    monkeypatch.setattr("agent.tools.bash.bash.expand_path", lambda path: str(env_file))

    text = _print_then_hang(tool, "out(b'using '+os.environ['SERVICE_KEY'].encode()+b' TOKEN=xyz')")

    assert text.endswith("using [REDACTED] TOKEN=[REDACTED]")


def test_timeout_drops_a_character_cut_in_half(tool):
    text = _print_then_hang(tool, "out('进度 50%…完'.encode()[:-1])")

    assert text.endswith("进度 50%…")


@pytest.mark.parametrize("data, expected", [
    ("完成".encode(), "完成"),
    ("完成".encode()[:-1], "完"),
    ("a🎉".encode()[:-2], "a"),
    (b"\xffok", "\ufffdok"),
])
def test_only_an_incomplete_last_character_is_dropped(data, expected, monkeypatch):
    monkeypatch.setattr("agent.tools.bash.decode._fallback_encoding", lambda: "")

    assert decode_output(data, cut=True) == expected


def test_cut_output_in_the_console_encoding_is_still_decoded(monkeypatch):
    monkeypatch.setattr("agent.tools.bash.decode._fallback_encoding", lambda: "gbk")

    assert decode_output("正在复制".encode("gbk"), cut=True) == "正在复制"


@posix_only
def test_timeout_returns_when_a_detached_child_keeps_the_pipe_open(tool, tmp_path):
    # A child in its own session outlives the kill and never closes the pipe.
    pid_file = Path(tmp_path, "pid")
    child = f"import os,time; os.setsid(); open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(30)"
    started = time.monotonic()
    try:
        text = tool.execute({
            "command": f"echo started; {shlex.join([sys.executable, '-c', child])} & sleep 30",
            "timeout": 2,
        }).result
        assert time.monotonic() - started < 12
        assert text == f"{TIMED_OUT}\n\nOutput before the timeout:\nstarted\n"
    finally:
        if pid_file.exists():
            os.kill(int(pid_file.read_text()), 9)
