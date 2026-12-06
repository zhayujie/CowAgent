# encoding:utf-8
"""The cache-busting version has to change within a single second.

Both `/api/artifacts` and `/api/menu` put the file's modification time into the
URL as `v=`; the browser then treats a different `v` as a different file. The
mtime was cut down to whole seconds, so an agent that rewrites a file twice in
one second produced the same `v` both times and the console kept showing the
first copy. `files.py` already derives its ETag from `st_mtime_ns`, which is the
precision these two needed as well.
"""
import os
import re

import pytest

from channel.web.api import artifacts as artifacts_api
from channel.web.api import menu as menu_api

# Two timestamps 0.4 s apart: the same whole second, different nanoseconds.
_BASE_NS = 1_700_000_000_000_000_000

_VERSION_RE = re.compile(r"[?&]v=(\d+)")


class _Profile:
    workspace = ""
    name = "Agent"


def _row(path):
    return {
        "id": 1,
        "agent_id": "",
        "session_id": "s1",
        "session_title": "t",
        "turn_seq": 1,
        "path": str(path),
        "kind": "file",
        "size": 0,
        "source": "tool",
        "created_at": 0,
        "updated_at": 0,
        "session_exists": 0,
        "session_channel": "",
    }


def _version_of(url):
    match = _VERSION_RE.search(url or "")
    return match.group(1) if match else None


@pytest.fixture
def rewritten(tmp_path):
    """A file the caller can stamp with two timings in the same second."""
    path = tmp_path / "page.html"
    path.write_text("one", encoding="utf-8")

    def stamp(offset_ns):
        os.utime(path, ns=(_BASE_NS + offset_ns, _BASE_NS + offset_ns))
        return path

    return stamp


def test_the_menu_version_moves_within_one_second(rewritten, monkeypatch):
    monkeypatch.setattr(menu_api, "_is_path_allowed", lambda p: True)

    first = _version_of(menu_api._describe_artifact(str(rewritten(0)))["raw_url"])
    second = _version_of(menu_api._describe_artifact(str(rewritten(400_000_000)))["raw_url"])

    assert first and second
    assert first != second, "a rewrite in the same second must change `v`"


def test_the_artifacts_version_moves_within_one_second(rewritten):
    first = _version_of(artifacts_api._payload(_row(rewritten(0)), _Profile(), "")["raw_url"])
    second = _version_of(
        artifacts_api._payload(_row(rewritten(400_000_000)), _Profile(), "")["raw_url"]
    )

    assert first and second
    assert first != second, "a rewrite in the same second must change `v`"


def test_a_file_that_is_gone_still_has_no_url(rewritten):
    path = rewritten(0)
    path.unlink()
    payload = artifacts_api._payload(_row(path), _Profile(), "")
    assert payload["exists"] is False
    assert payload["raw_url"] == ""
