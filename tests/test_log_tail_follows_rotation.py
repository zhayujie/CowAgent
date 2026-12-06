# encoding:utf-8
"""The log tail must follow `run.log` when the file is replaced.

The stream opens the file and keeps that handle. A restart recreates
`run.log`, and an operator can rotate it by hand — either way the handle keeps
the *old* inode, so the tail polls a file nobody appends to any more and the
viewer goes quiet with no error. Comparing device and inode is what tells the
two apart; `tail -F` does the same for the same reason.

The end-to-end rotation case only runs on POSIX: Windows refuses to replace a
file that is still open, so there is nothing to simulate there.
"""
import json
import os
import sys

import pytest

from channel.web.api import logs as api


def _frames(generator, limit=12):
    """Pull up to *limit* frames, decoding the JSON ones."""
    out = []
    for _ in range(limit):
        try:
            frame = next(generator)
        except StopIteration:
            break
        text = frame.decode("utf-8")
        if text.startswith("data: "):
            out.append(json.loads(text[len("data: "):]))
    return out


@pytest.fixture
def tail(tmp_path, monkeypatch):
    path = tmp_path / "run.log"
    path.write_text("one\n", encoding="utf-8")
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api, "get_data_root", lambda: str(tmp_path))
    monkeypatch.setattr(api.web, "header", lambda *a, **kw: None)
    monkeypatch.setattr(api.time, "sleep", lambda *_: None)
    return path


def test_the_same_file_keeps_the_same_handle(tail):
    handle = open(tail, "r", encoding="utf-8")
    try:
        assert api._follow_replaced(str(tail), handle) is handle
    finally:
        handle.close()


def test_a_path_pointing_at_another_file_is_reopened(tmp_path, tail):
    """The mechanism on its own: two distinct inodes, one path each."""
    other = tmp_path / "rotated.log"
    other.write_text("rotated\n", encoding="utf-8")

    handle = open(tail, "r", encoding="utf-8")
    followed = api._follow_replaced(str(other), handle)

    assert followed is not handle, "the old inode must not be followed"
    assert followed.read().strip() == "rotated"
    assert handle.closed, "the handle on the old inode must be closed"


def test_an_unreadable_replacement_is_not_fatal(tail):
    """A path that cannot be opened leaves the tail on what it has."""
    handle = open(tail, "r", encoding="utf-8")
    try:
        assert api._follow_replaced(str(tail.parent / "does-not-exist.log"), handle) is handle
    finally:
        handle.close()


def test_appended_lines_still_arrive(tail):
    generator = api.LogsHandler().GET()
    first = next(generator)
    assert b'"type": "init"' in first

    with open(tail, "a", encoding="utf-8") as f:
        f.write("two\n")

    lines = [f["content"].strip() for f in _frames(generator) if f["type"] == "line"]
    assert "two" in lines


@pytest.mark.skipif(sys.platform == "win32",
                    reason="Windows refuses to replace a file that is still open")
def test_a_replaced_log_is_picked_up_by_the_tail(tail):
    generator = api.LogsHandler().GET()
    first = next(generator)
    assert "one" in first.decode("utf-8")

    replacement = tail.with_suffix(".new")
    replacement.write_text("rotated\n", encoding="utf-8")
    os.replace(replacement, tail)

    lines = [f["content"].strip() for f in _frames(generator) if f["type"] == "line"]
    assert "rotated" in lines
