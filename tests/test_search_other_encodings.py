"""search_files finds text in files that aren't UTF-8, with every backend.

rg, grep and Select-String take a file for UTF-8. A CSV that Excel saved on
Chinese Windows is GBK: a search for a Chinese word said that there was no
match, and a line found through its ASCII part came back as garbage.
"""

import shutil
import sys

import pytest

from agent.tools.search_files.search_files import SearchFiles

GBK = "姓名,部门,工资\n张三,研发部,12000\n李四,市场部,9800 total\n"
UTF8 = "研发部 is the R&D department\n"


def _available_backends():
    names = ["_backend_python"]
    if shutil.which("rg"):
        names.append("_backend_rg")
    if sys.platform != "win32" and shutil.which("grep"):
        names.append("_backend_grep")
    if sys.platform == "win32" and shutil.which("powershell"):
        names.append("_backend_powershell")
    return names


@pytest.fixture(params=_available_backends())
def tool(request, tmp_path):
    (tmp_path / "bill.csv").write_bytes(GBK.encode("gbk"))
    (tmp_path / "notes.txt").write_text(UTF8, encoding="utf-8")
    (tmp_path / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0 total \xff\0\n")
    tool = SearchFiles({"cwd": str(tmp_path)})
    tool._pick_backend = lambda: getattr(tool, request.param)
    return tool


def search(tool, pattern, **args):
    result = tool.execute({"pattern": pattern, **args})
    assert result.status == "success", result.result
    return result.result


def test_finds_a_chinese_word_in_a_gbk_file(tool):
    assert search(tool, "研发部")["matches"] == [
        {"file": "bill.csv", "line": 2, "match": "张三,研发部,12000"},
        {"file": "notes.txt", "line": 1, "match": UTF8.strip()},
    ]


@pytest.mark.parametrize("args, key, expected", [
    ({"output_mode": "files"}, "files", ["bill.csv", "notes.txt"]),
    ({"output_mode": "count"}, "counts",
     [{"file": "bill.csv", "count": 1}, {"file": "notes.txt", "count": 1}]),
    ({"output_mode": "files", "file_glob": "*.csv"}, "files", ["bill.csv"]),
    ({"output_mode": "files", "path": "bill.csv"}, "files", ["bill.csv"]),
])
def test_finds_it_in_every_mode_and_scope(tool, args, key, expected):
    assert search(tool, "研发部", **args)[key] == expected


def test_shows_a_line_that_an_ascii_pattern_finds(tool):
    matches = search(tool, "9800")["matches"]

    assert matches == [{"file": "bill.csv", "line": 3, "match": "李四,市场部,9800 total"}]


def test_a_letter_pattern_still_reads_chinese_text_as_letters(tool, tmp_path):
    # Byte by byte, "x" would stand at a word boundary, and "." for a third of a character.
    (tmp_path / "words.txt").write_text("部x\na部b\n", encoding="utf-8")

    assert search(tool, r"\bx", file_glob="words.txt")["matches"] == []
    assert [row["line"] for row in search(tool, "a.b", file_glob="words.txt")["matches"]] == [2]


@pytest.mark.parametrize("mode, key", [("content", "matches"), ("count", "counts")])
def test_a_file_that_grep_cannot_show_does_not_spoil_the_next_path(tool, tmp_path, mode, key):
    # Of the picture and the GBK file, grep only says that they match. Some
    # versions say so among the results, and that became part of the next path.
    (tmp_path / "z.txt").write_text("the total is 9800\n", encoding="utf-8")

    rows = search(tool, "total", output_mode=mode)[key]

    assert [row["file"] for row in rows if row["file"] != "picture.png"] == ["bill.csv", "z.txt"]


@pytest.mark.skipif(shutil.which("rg") is None, reason="requires the real ripgrep executable")
def test_ripgrep_finds_a_regex_that_runs_over_chinese_text(tmp_path, monkeypatch):
    # A dot matches no byte of a GBK character, so ripgrep itself has no match.
    source = '// 读取部门工资表\nload("bill.csv");\nlog("ok"); // 完成 TODO\n'
    (tmp_path / "main.cpp").write_bytes(source.encode("gbk"))
    (tmp_path / "ripgreprc").write_text("--color=always\n", encoding="utf-8")
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", str(tmp_path / "ripgreprc"))
    tool = SearchFiles({"cwd": str(tmp_path)})
    tool._pick_backend = lambda: tool._backend_rg

    for pattern in (r"//.*TODO", r"// \S+ TODO", r"[^\x00-\x7F]+ TODO"):
        assert search(tool, pattern)["matches"] == [
            {"file": "main.cpp", "line": 3, "match": 'log("ok"); // 完成 TODO'},
        ]


@pytest.mark.skipif(shutil.which("rg") is None, reason="requires the real ripgrep executable")
def test_ripgrep_still_leaves_out_what_gitignore_names(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".gitignore").write_text("export/\n", encoding="utf-8")
    (tmp_path / "export").mkdir()
    for folder in (tmp_path, tmp_path / "export"):
        (folder / "bill.csv").write_bytes(GBK.encode("gbk"))
    tool = SearchFiles({"cwd": str(tmp_path)})
    tool._pick_backend = lambda: tool._backend_rg

    assert search(tool, "研发部", output_mode="files")["files"] == ["bill.csv"]
    assert search(tool, "研发部", output_mode="files", no_ignore=True)["files"] == [
        "bill.csv", "export/bill.csv",
    ]
