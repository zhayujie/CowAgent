# encoding:utf-8
"""workspace-write lets commands write /tmp, as the shell sandbox does.

On macOS the per-user temp dir is not /tmp, so only adding the temp dir left
plain ``echo x > /tmp/f`` refused although the sandbox allows it.
"""
import os

import pytest

from agent.permission.policy import WORKSPACE_WRITE, check_tool_call

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX /tmp")


def _bash(command, ws):
    return check_tool_call(WORKSPACE_WRITE, "bash", {"command": command}, cwd=str(ws))


def test_tmp_is_writable(tmp_path):
    assert _bash("echo x > /tmp/cow_tmp_check", tmp_path).allowed
    assert check_tool_call(WORKSPACE_WRITE, "write", {"path": "/tmp/cow_note.txt"}, cwd=str(tmp_path)).allowed


def test_outside_is_still_refused(tmp_path):
    assert not _bash("echo x > /etc/cow_check", tmp_path).allowed
    assert not _bash("echo x > /opt/cow_check", tmp_path).allowed
    assert not _bash("echo x > /tmpfoo/cow_check", tmp_path).allowed
