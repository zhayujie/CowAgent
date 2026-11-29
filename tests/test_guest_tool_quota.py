"""Guest writes and edits count only the change they actually make toward the storage quota."""

from unittest.mock import patch

import pytest

from agent.guest.paths import PathGuard
from agent.guest.tools import GuestTool
from agent.tools.edit.edit import Edit
from agent.tools.write.write import Write


@pytest.mark.parametrize("previous, content, limit, allowed", [
    ("0123456789", "x", 10, True),
    ("0123456789", "abcdefghij", 10, True),
    ("ééééé", "é", 10, True),
    ("1234", "123456", 6, True),
    ("1234", "1234567", 6, False),
    (None, "123456", 6, True),
    (None, "éééé", 6, False),
])
def test_write_checks_projected_usage(tmp_path, previous, content, limit, allowed):
    target = tmp_path / "notes.txt"
    if previous is not None:
        target.write_text(previous, encoding="utf-8")
    (tmp_path / "other.txt").write_text("abc", encoding="utf-8")
    guard = PathGuard.build(str(tmp_path))
    tool = GuestTool(Write(), guard, ["path"], write=True, max_work_bytes=limit + 3)

    result = tool.execute({"path": "/work/notes.txt", "content": content})

    assert result.status == ("success" if allowed else "error"), result.result
    if allowed:
        assert target.read_text(encoding="utf-8") == content
        assert guard.work_usage_bytes() <= limit + 3
    else:
        assert "storage is full" in result.result
        if previous is None:
            assert not target.exists()
        else:
            assert target.read_text(encoding="utf-8") == previous


@pytest.mark.parametrize("content, old_text, new_text, replace_all, limit, expected", [
    ("0123456789", "0123456789", "x", False, 10, "x"),
    ("ééééé", "ééééé", "x", False, 10, "x"),
    ("abc abc", "abc", "x", True, 7, "x x"),
    ("x x", "x", "é", True, 5, "é é"),
    ("x x", "x", "é", True, 4, None),
    ("abc", "a", "aa", False, 3, None),
    ("abc\n", "", "x", True, 4, None),
])
def test_edit_checks_projected_usage(tmp_path, content, old_text, new_text, replace_all, limit, expected):
    target = tmp_path / "notes.txt"
    target.write_text(content, encoding="utf-8")
    guard = PathGuard.build(str(tmp_path))
    tool = GuestTool(Edit(), guard, ["path"], write=True, max_work_bytes=limit)

    result = tool.execute({"path": "notes.txt", "oldText": old_text,
                           "newText": new_text, "replaceAll": replace_all})

    assert result.status == ("success" if expected is not None else "error"), result.result
    if expected is not None:
        assert target.read_text(encoding="utf-8") == expected
        assert guard.work_usage_bytes() <= limit
    else:
        assert "storage is full" in result.result
        assert target.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("content, old_text, new_text", [
    # replaceAll on a CRLF file: oldText uses LF, so a raw byte count finds nothing.
    (b"a\r\nb\r\na\r\nb\r\n", "a\nb", "x" * 40),
    # oldText copied with the read tool's `12|` gutter.
    (b"x\n", "1|x", "y" * 40),
    # Whitespace-flexible fuzzy match.
    (b"def f():\n    return   1\n", "def f():\n    return 1", "def f():\n    return " + "1" * 40),
])
def test_edit_quota_is_measured_not_estimated(tmp_path, content, old_text, new_text):
    target = tmp_path / "notes.txt"
    target.write_bytes(content)
    guard = PathGuard.build(str(tmp_path))
    tool = GuestTool(Edit(), guard, ["path"], write=True, max_work_bytes=len(content) + 10)
    args = {"path": "notes.txt", "oldText": old_text, "newText": new_text, "replaceAll": True}

    result = tool.execute(args)

    assert result.status == "error", result.result
    assert "storage is full" in result.result
    assert target.read_bytes() == content

    # The same edit goes through once the quota leaves room for it.
    tool.max_work_bytes = 10_000
    assert tool.execute(args).status == "success"
    assert target.read_bytes() != content


def test_rejected_write_removes_new_file_and_directories(tmp_path):
    guard = PathGuard.build(str(tmp_path))
    tool = GuestTool(Write(), guard, ["path"], write=True, max_work_bytes=5)

    result = tool.execute({"path": "/work/a/b/notes.txt", "content": "123456"})

    assert result.status == "error"
    assert "storage is full" in result.result
    assert not (tmp_path / "a").exists()


def test_shrinking_edit_allowed_when_already_over_quota(tmp_path):
    target = tmp_path / "notes.txt"
    target.write_text("0123456789", encoding="utf-8")
    guard = PathGuard.build(str(tmp_path))
    tool = GuestTool(Edit(), guard, ["path"], write=True, max_work_bytes=5)

    result = tool.execute({"path": "notes.txt", "oldText": "0123456789", "newText": "0123"})

    assert result.status == "success", result.result
    assert target.read_text(encoding="utf-8") == "0123"


def test_unreadable_file_falls_back_to_whole_new_text(tmp_path):
    target = tmp_path / "notes.txt"
    target.write_text("abc", encoding="utf-8")
    guard = PathGuard.build(str(tmp_path))
    tool = GuestTool(Write(), guard, ["path"], write=True, max_work_bytes=4)
    real_open = open

    def fake_open(path, mode="r", *a, **kw):
        if str(path) == str(target) and mode == "rb":
            raise PermissionError(path)
        return real_open(path, mode, *a, **kw)

    with patch("agent.guest.tools.open", side_effect=fake_open, create=True):
        # The file can't be snapshotted, so the change could not be undone:
        # count the whole new text, as before.
        result = tool.execute({"path": "notes.txt", "content": "xy"})

    assert result.status == "error"
    assert "storage is full" in result.result
    assert target.read_text(encoding="utf-8") == "abc"
