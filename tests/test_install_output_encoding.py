"""git and npm write UTF-8, which the ANSI code page of Windows cannot always decode."""

import subprocess
import sys

import pytest

from agent.external import probe
from agent.plugin.host import PluginHost

# What git prints when the clone goes below a home folder named 张三, then a byte that no encoding has.
_OUTPUT = "fatal: C:/Users/张三/plugin: not found ✖ "
_CHILD = f"import sys; sys.stderr.buffer.write({_OUTPUT.encode('utf-8') + bytes([255])!r}); sys.exit(1)"


@pytest.fixture(autouse=True)
def failing_command(monkeypatch):
    """Run a child that fails, and decode with cp936 when the caller names no encoding."""
    real_run = subprocess.run

    def run(argv, **kwargs):
        kwargs.setdefault("encoding", "cp936")
        return real_run([sys.executable, "-c", _CHILD], **kwargs)

    monkeypatch.setattr(subprocess, "run", run)


def test_plugin_install_reports_why_git_failed(tmp_path):
    host = PluginHost(
        builtin_dir=tmp_path / "builtin", user_dir=tmp_path / "user", state_file=tmp_path / "state.json"
    )
    ok, message = host.install("https://example.com/plugin.git")
    assert not ok
    assert _OUTPUT.strip() in message


def test_engine_install_reports_why_npm_failed(monkeypatch):
    monkeypatch.setattr(probe, "get_preset", lambda name: {"install": ["npm", "install"]})
    monkeypatch.setattr(probe.shutil, "which", lambda name: name)
    assert _OUTPUT in probe.install("engine")["output"]
