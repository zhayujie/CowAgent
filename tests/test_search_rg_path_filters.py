"""Directory filters must also work with ripgrep, whatever directory the service was started in."""

import shutil
import subprocess

import pytest

from agent.tools.search_files.search_files import SearchFiles

needs_rg = pytest.mark.skipif(shutil.which("rg") is None, reason="requires the real ripgrep executable")


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    for path in ["root.py", "src/direct.py", "src/nested/deep.py", "src/note.txt", "other/outside.py"]:
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("needle\nneedle again\n", encoding="utf-8")
    return root


def _search(root, **args):
    tool = SearchFiles({"cwd": str(root)})
    tool._pick_backend = lambda: tool._backend_rg
    result = tool.execute({"pattern": "needle", **args})
    assert result.status == "success", result.result
    return result.result


def _names(data, mode):
    if mode == "files":
        return data["files"]
    rows = data["counts"] if mode == "count" else data["matches"]
    return sorted({row["file"] for row in rows})


@needs_rg
@pytest.mark.parametrize("file_glob, expected", [
    ("src/*.py", ["src/direct.py"]),
    ("src/**/*.py", ["src/direct.py", "src/nested/deep.py"]),
    ("src/**/*.{py,txt}", ["src/direct.py", "src/nested/deep.py", "src/note.txt"]),
    ("missing/*.py", []),
    ("*.py", ["other/outside.py", "root.py", "src/direct.py", "src/nested/deep.py"]),
])
@pytest.mark.parametrize("mode", ["files", "content", "count"])
def test_path_filter(source, file_glob, expected, mode):
    assert _names(_search(source, file_glob=file_glob, output_mode=mode), mode) == expected


@needs_rg
def test_path_filter_is_relative_to_the_searched_folder(source, tmp_path):
    assert _search(source, path="src", file_glob="nested/*.py", output_mode="files")["files"] == ["nested/deep.py"]

    link = tmp_path / "link"
    try:
        link.symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")
    assert _search(link, file_glob="src/*.py", output_mode="files")["files"] == ["src/direct.py"]


@needs_rg
def test_path_filter_finds_text_in_other_encodings(source):
    (source / "src" / "gbk.txt").write_bytes("\u4e2d\u6587\n".encode("gbk"))

    data = _search(source, pattern="\u4e2d\u6587", file_glob="src/*.txt")

    assert data["matches"] == [{"file": "src/gbk.txt", "line": 1, "match": "\u4e2d\u6587"}]


def test_ripgrep_runs_in_the_searched_folder(source, monkeypatch):
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd[-1], kwargs.get("cwd")))
        return subprocess.CompletedProcess(cmd, 0, b"./src/direct.py\0", b"")

    monkeypatch.setattr(subprocess, "run", run)

    data = _search(source, pattern="needle", file_glob="src/*.py", output_mode="files")

    assert data["files"] == ["src/direct.py"]
    assert calls == [(".", str(source))]
