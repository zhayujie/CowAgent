"""A folder with more entries than the file manager shows keeps its folders and its newest files."""

import os

import pytest

from agent.workspace import service as service_module
from agent.workspace.service import WorkspaceService


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(service_module, "MAX_ENTRIES", 10)
    for i in range(40):
        path = tmp_path / f"image_{i:02d}.png"
        path.write_bytes(b"x")
        # Creation order says nothing about the modification time.
        mtime = 1_700_000_000 + i * 7 % 40
        os.utime(path, (mtime, mtime))
        if i in (5, 20):
            (tmp_path / f"folder_{i:02d}").mkdir()
    return tmp_path


def test_long_listing_keeps_folders_and_the_newest_files(folder):
    result = WorkspaceService(str(folder)).list_dir("")

    newest = sorted(folder.glob("*.png"), key=os.path.getmtime, reverse=True)[:8]
    assert [e["name"] for e in result["entries"]] == ["folder_05", "folder_20", *(p.name for p in newest)]
    assert result["truncated"] is True


def test_listing_that_just_fits_is_complete(folder):
    for path in list(folder.glob("*.png"))[8:]:
        path.unlink()
    (folder / ".hidden").write_bytes(b"x")

    result = WorkspaceService(str(folder)).list_dir("")

    assert len(result["entries"]) == 10
    assert result["truncated"] is False
