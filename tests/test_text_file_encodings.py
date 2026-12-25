"""Text files in other encodings than UTF-8 are read as the text they hold, and
the edit and write tools save them in the encoding they have.

Excel saves a CSV in the code page of the system, GBK on Chinese Windows, and so
do many programs that export bills and logs. The read and edit tools refused such
a file as "not a valid text file", the write tool turned it into UTF-8, which
Excel shows as garbage, and the knowledge import stored it as garbage.
"""

import codecs

import chardet
import pytest

from agent.knowledge.service import KnowledgeService
from agent.tools.edit.edit import Edit
from agent.tools.read.read import Read
from agent.tools.write.write import Write
from common import text_encoding

CSV = "姓名,部门,工资\n张三,研发部,12000\n李四,市场部,9800\n"
MOSTLY_ASCII = "id,name,price,city\n" + "".join(
    f"{i},item{i},{i * 3}.50,{'北京' if i % 7 == 0 else 'NY'}\n" for i in range(1, 60)
)
TEXTS = {
    "gbk-csv": (CSV, "gbk", "gbk"),
    "gbk-one-word": ("name=测试\nport=8080\n", "gbk", "gbk"),
    "gbk-mostly-ascii": (MOSTLY_ASCII, "gbk", "gbk"),
    "gbk-after-100-kb-of-ascii": (("x" * 99 + "\n") * 1000 + "备注：完成\n", "gbk", "gbk"),
    "gb18030-only-characters": (CSV + "𠮷野家\n", "gb18030", "gb18030"),
    "big5": ("姓名,部門,薪資\n張三,研發部,12000\n這是一個測試檔案。\n", "big5", "cp950"),
    "shift-jis": ("氏名,部署,金額\n山田太郎,営業部,12000\n佐藤花子,開発部,9800\n", "cp932", "cp932"),
    "euc-jp": ("会議の議事録\n来週の水曜日に最初の版を納品します。\n", "euc_jp", "euc_jp"),
    "euc-kr": ("이름,부서,금액\n김철수,영업부,12000\n이영희,개발부,9800\n", "cp949", "cp949"),
    "utf-16-le": (CSV, "utf-16", "utf-16"),
}


both_tools = pytest.mark.parametrize("tool", [Edit, Write], ids=["edit", "write"])


def add_text(tool, path, text, more):
    """Append with the edit tool, or save all of the text again with the write tool."""
    args = {"oldText": "", "newText": more} if tool is Edit else {"content": text + more}
    return tool({"cwd": str(path.parent)}).execute({"path": path.name, **args})


@pytest.fixture(autouse=True)
def no_code_page(monkeypatch):
    """As on Linux and macOS, where no code page of the system gives a hint."""
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: "")


@pytest.fixture(params=TEXTS.values(), ids=TEXTS)
def text_file(request, tmp_path):
    text, encoding, name = request.param
    path = tmp_path / "file.csv"
    path.write_bytes(text.encode(encoding))
    return path, text, name


def test_read_returns_the_text_and_its_encoding(text_file):
    path, text, name = text_file

    result = Read({"cwd": str(path.parent)}).execute({"path": path.name, "offset": -1})

    assert result.status == "success", result.result
    assert result.result["content"].split("|", 1)[1] == text.splitlines()[-1]
    assert result.result["total_lines"] == len(text.splitlines())
    assert result.result["encoding"] == name


@pytest.mark.parametrize("text, encoding, name", TEXTS.values(), ids=TEXTS)
def test_edit_saves_the_file_in_its_own_encoding(tmp_path, monkeypatch, text, encoding, name):
    if name in ("cp949", "cp950", "euc_jp"):
        # Files this short are only certain with a hint from the system.
        monkeypatch.setattr(text_encoding, "system_code_page", lambda: name)
    path = tmp_path / "file.csv"
    path.write_bytes(text.encode(encoding))
    last = text.splitlines()[-1]

    result = Edit({"cwd": str(tmp_path)}).execute({"path": "file.csv", "oldText": last, "newText": last + "!"})

    assert result.status == "success", result.result
    assert result.result["encoding"] == name
    assert path.read_bytes() == text.replace(last, last + "!").encode(encoding)


@pytest.mark.parametrize("text, encoding, name", TEXTS.values(), ids=TEXTS)
def test_write_saves_the_file_in_its_own_encoding(tmp_path, monkeypatch, text, encoding, name):
    if name in ("cp949", "cp950", "euc_jp"):
        # Files this short are only certain with a hint from the system.
        monkeypatch.setattr(text_encoding, "system_code_page", lambda: name)
    path = tmp_path / "file.csv"
    path.write_bytes(text.encode(encoding))
    header, *rows = text.splitlines(keepends=True)
    content = "".join([header, *reversed(rows)])

    result = Write({"cwd": str(tmp_path)}).execute({"path": "file.csv", "content": content})

    assert result.status == "success", result.result
    assert result.result["encoding"] == name
    assert path.read_bytes() == content.encode(encoding)
    assert result.result["bytes_written"] == len(content.encode(encoding))


@both_tools
@pytest.mark.parametrize("ending", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize(
    "bom, encoding",
    [
        (b"", "gbk"),
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ],
    ids=["gbk", "utf-8-bom", "utf-16-le", "utf-16-be"],
)
def test_the_byte_order_mark_and_the_line_endings_stay(tmp_path, tool, bom, encoding, ending):
    path = tmp_path / "file.csv"
    path.write_bytes(bom + CSV.replace("\n", ending).encode(encoding))
    row = "王五,财务部,8800\n"

    result = add_text(tool, path, CSV, row)

    assert result.status == "success", result.result
    assert path.read_bytes() == bom + (CSV + row).replace("\n", ending).encode(encoding)


def test_edit_keeps_the_bytes_of_unchanged_lines(tmp_path, monkeypatch):
    # Shift_JIS has two codes for 髙. Windows writes FB FC, and Python EE E0.
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: "cp932")
    text = "氏名,部署,金額\n髙橋一郎,営業部,12000\n佐藤花子,開発部,9800\n"
    data = text.encode("cp932").replace(b"\xee\xe0", b"\xfb\xfc")
    # A second copy of the same row uses the other byte sequence.
    data += text.splitlines(keepends=True)[1].encode("cp932")
    (tmp_path / "file.csv").write_bytes(data)

    result = Edit({"cwd": str(tmp_path)}).execute({"path": "file.csv", "oldText": "9800", "newText": "9900"})

    assert result.status == "success", result.result
    assert (tmp_path / "file.csv").read_bytes() == data.replace(b"9800", b"9900")


def test_a_few_names_are_edited_in_the_code_page_of_the_system(tmp_path, monkeypatch):
    # chardet takes this name for Korean.
    monkeypatch.setattr(chardet, "detect", lambda data: {"encoding": "EUC-KR"})
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: "cp936")
    (tmp_path / "names.txt").write_bytes("黄磊\n".encode("gbk"))

    result = Edit({"cwd": str(tmp_path)}).execute({"path": "names.txt", "oldText": "", "newText": "李杰\n"})

    assert result.status == "success", result.result
    assert result.result["encoding"] == "gbk"
    assert (tmp_path / "names.txt").read_bytes() == "黄磊\n李杰\n".encode("gbk")


@both_tools
def test_a_file_whose_encoding_is_not_certain_is_left_alone(tmp_path, monkeypatch, tool):
    monkeypatch.setattr(chardet, "detect", lambda data: {"encoding": "EUC-KR"})
    (tmp_path / "names.txt").write_bytes("黄磊\n".encode("gbk"))

    result = add_text(tool, tmp_path / "names.txt", "黄磊\n", "李杰\n")

    assert result.status == "error"
    assert "not certain (cp949 or gbk)" in result.result
    assert (tmp_path / "names.txt").read_bytes() == "黄磊\n".encode("gbk")


def test_edit_accepts_a_longer_file_without_a_code_page(tmp_path):
    text = "".join(f"{i},{line}\n" for i in range(8) for line in TEXTS["euc-kr"][0].splitlines())
    (tmp_path / "file.csv").write_bytes(text.encode("cp949"))

    result = Edit({"cwd": str(tmp_path)}).execute({"path": "file.csv", "oldText": "", "newText": "홍길동\n"})

    assert result.status == "success", result.result
    assert (tmp_path / "file.csv").read_bytes() == (text + "홍길동\n").encode("cp949")


def test_big5_text_is_not_taken_for_gb18030(tmp_path, monkeypatch):
    # chardet 5 and 6 say GB2312 for some Big5 files.
    monkeypatch.setattr(chardet, "detect", lambda data: {"encoding": "GB2312"})
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: "cp950")
    (tmp_path / "file.txt").write_bytes(("這是一個測試檔案。\n" * 20).encode("big5"))

    result = Read({"cwd": str(tmp_path)}).execute({"path": "file.txt", "limit": 1})

    assert result.result["encoding"] == "cp950"
    assert result.result["content"].startswith("1|這是一個測試檔案。")


@both_tools
@pytest.mark.parametrize(
    "text, encoding, new_text, missing",
    [
        (CSV, "gbk", "✅ 完成 ⚠ ✅", "'✅' (U+2705), '⚠' (U+26A0)"),
        ("Имя;Отдел\nИванов;Продажи\n", "cp1251", "中", "'中' (U+4E2D)"),
    ],
    ids=["gbk", "cp1251"],
)
def test_the_characters_that_the_encoding_lacks_are_named(tmp_path, monkeypatch, tool, text, encoding, new_text, missing):
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: encoding)
    path = tmp_path / "file.csv"
    path.write_bytes(text.encode(encoding))

    result = add_text(tool, path, text, new_text)

    assert result.status == "error"
    assert f"{encoding}, which has no {missing}." in result.result
    assert path.read_bytes() == text.encode(encoding)


@pytest.mark.parametrize("encoding", ["gbk", "utf-8-sig", "utf-16"])
@pytest.mark.parametrize(
    "name, text",
    [
        ("mcp.json", '{"name": "测试"}\n'),
        ("config.yaml", "name: 测试\n"),
        ("config.toml", 'name = "测试"\n'),
        ("USER.md", "# 测试\n"),
    ],
)
def test_formats_that_are_utf8_are_saved_without_a_byte_order_mark(tmp_path, name, text, encoding):
    (tmp_path / name).write_bytes(text.encode(encoding))

    result = Write({"cwd": str(tmp_path)}).execute({"path": name, "content": text + "\n"})

    assert result.status == "success", result.result
    assert (tmp_path / name).read_bytes() == (text + "\n").encode("utf-8")


@pytest.mark.parametrize(
    "name, old, new",
    [
        ("page.html", '<meta charset="gb2312">', '<meta charset="UTF-8">'),
        ("page.html", '<meta charset="gb2312">', '<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'),
        ("style.css", '@charset "gbk";', '@charset "utf-8";'),
        ("data.xml", '<?xml version="1.0" encoding="gb2312"?>', '<?xml version="1.0" encoding="UTF-8"?>'),
        ("data.xml", '<?xml version="1.0" encoding="gb2312"?>', '<?xml version="1.0"?>'),
        ("script.py", "# coding: gbk", "#!/usr/bin/env python\n# -*- coding: utf-8 -*-"),
        ("script.py", "# coding: gbk", "open('names.csv', encoding='gbk')"),
        ("run.bat", "@echo off", "@echo off\nchcp 65001 >nul"),
    ],
)
def test_content_that_says_it_is_utf8_is_saved_as_utf8(tmp_path, name, old, new):
    path = tmp_path / name
    path.write_bytes(f"{old}\n{CSV}".encode("gbk"))
    write = Write({"cwd": str(tmp_path)})

    result = write.execute({"path": name, "content": f"{old}\n{CSV}{CSV}"})

    assert result.result["encoding"] == "gbk"
    assert path.read_bytes() == f"{old}\n{CSV}{CSV}".encode("gbk")

    result = write.execute({"path": name, "content": f"{new}\n{CSV}"})

    assert "encoding" not in result.result
    assert path.read_bytes() == f"{new}\n{CSV}".encode("utf-8")


@pytest.mark.parametrize(
    "name, old, new",
    [
        ("page.html", '<meta charset="gb2312">', '<meta charset="UTF-8">'),
        ("data.xml", '<?xml version="1.0" encoding="gb2312"?>', '<?xml version="1.0" encoding="UTF-8"?>'),
        ("script.py", "# coding: gbk", "# coding: utf-8"),
        ("run.bat", "@echo off", "@echo off\nchcp 65001 >nul"),
    ],
)
def test_an_edit_that_makes_a_file_say_it_is_utf8_saves_it_as_utf8(tmp_path, name, old, new):
    path = tmp_path / name
    path.write_bytes(f"{old}\n{CSV}".encode("gbk"))
    edit = Edit({"cwd": str(tmp_path)})

    result = edit.execute({"path": name, "oldText": "张三", "newText": "李四"})

    assert result.result["encoding"] == "gbk"
    text = f"{old}\n{CSV}".replace("张三", "李四")
    assert path.read_bytes() == text.encode("gbk")

    result = edit.execute({"path": name, "oldText": old, "newText": new})

    assert result.status == "success", result.result
    assert "encoding" not in result.result
    assert path.read_bytes() == text.replace(old, new).encode("utf-8")


def test_an_edit_keeps_the_encoding_of_a_format_that_is_usually_utf8(tmp_path):
    path = tmp_path / "notes.md"
    path.write_bytes(f"# 笔记\n{CSV}".encode("gbk"))

    result = Edit({"cwd": str(tmp_path)}).execute({"path": "notes.md", "oldText": "# 笔记", "newText": "# 记录"})

    assert result.result["encoding"] == "gbk"
    assert path.read_bytes() == f"# 记录\n{CSV}".encode("gbk")


@pytest.mark.parametrize(
    "name, text, bom",
    [
        ("deploy", "#!/bin/sh\necho 测试\n", b""),
        ("run.bat", "@echo off\necho 测试\n", b""),
        # Windows PowerShell reads a script without the mark in the system's code page.
        ("run.ps1", "# coding: utf-8\necho 测试\n", codecs.BOM_UTF8),
    ],
)
def test_scripts_keep_the_byte_order_mark_only_where_it_does_no_harm(tmp_path, name, text, bom):
    (tmp_path / name).write_bytes(text.encode("utf-8-sig"))

    result = Write({"cwd": str(tmp_path)}).execute({"path": name, "content": text + "echo 完成\n"})

    assert result.status == "success", result.result
    assert (tmp_path / name).read_bytes() == bom + (text + "echo 完成\n").encode("utf-8")


def test_ascii_content_needs_no_certain_encoding(tmp_path, monkeypatch):
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: "")
    (tmp_path / "names.txt").write_bytes("黄磊\n".encode("gbk"))

    result = Write({"cwd": str(tmp_path)}).execute({"path": "names.txt", "content": "Lei\n"})

    assert result.status == "success", result.result
    assert (tmp_path / "names.txt").read_bytes() == b"Lei\n"


def test_a_long_list_of_missing_characters_is_cut(tmp_path):
    (tmp_path / "file.csv").write_bytes(CSV.encode("gbk"))
    emoji = "".join(map(chr, range(0x1F600, 0x1F61E)))

    result = Write({"cwd": str(tmp_path)}).execute({"path": "file.csv", "content": CSV + emoji})

    assert "'\U0001f609' (U+1F609) and 20 more. Nothing was written" in result.result
    assert "U+FEFF" in result.result


@pytest.mark.parametrize(
    "original",
    [CSV.encode("gbk"), CSV.encode("utf-8-sig"), CSV.encode("utf-16")],
    ids=["gbk", "utf-8-bom", "utf-16"],
)
def test_content_with_its_own_byte_order_mark_is_saved_as_utf8(tmp_path, original):
    (tmp_path / "file.csv").write_bytes(original)

    result = Write({"cwd": str(tmp_path)}).execute({"path": "file.csv", "content": "\ufeff" + CSV})

    assert result.status == "success", result.result
    assert "encoding" not in result.result
    assert (tmp_path / "file.csv").read_bytes() == CSV.encode("utf-8-sig")


def test_knowledge_import_stores_the_text(text_file, tmp_path, monkeypatch):
    path, text, _ = text_file
    notes = tmp_path / "knowledge" / "notes"
    notes.mkdir(parents=True)
    service = KnowledgeService(str(tmp_path))
    monkeypatch.setattr(service, "_reindex", lambda *args, **kwargs: None)

    result = service.import_documents("notes", [{"filename": "a.txt", "content": path.read_bytes()}])

    assert result["imported"] == 1, result
    assert (notes / "a.md").read_bytes().decode("utf-8") == text


def test_the_code_page_of_the_system_is_used_for_other_languages(tmp_path, monkeypatch):
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: "cp1251")
    (tmp_path / "file.txt").write_bytes("Имя;Отдел\nИванов;Продажи\n".encode("cp1251"))

    result = Read({"cwd": str(tmp_path)}).execute({"path": "file.txt"})

    assert result.result["content"] == "1|Имя;Отдел\n2|Иванов;Продажи"
    assert result.result["encoding"] == "cp1251"


@pytest.mark.parametrize(
    "data, code_page",
    [
        (b"\x7fELF\x02\x01\x01\x00\x00\x00\xb8\xc0\xb0\xa1", ""),
        ("Gr\u00f6\u00dfe;stra\u00dfe\nna\u00efve;caf\u00e9\n".encode("cp1252"), ""),
        # What `echo - d\u00e9j\u00e0 >> notes.md` in cmd leaves behind.
        ("- caf\u00e9 r\u00e9serv\u00e9\n- h\u00f4tel pay\u00e9\n".encode("utf-8") + "- d\u00e9j\u00e0\r\n".encode("cp437"), "cp1252"),
    ],
    ids=["binary", "western-text-without-a-hint", "utf-8-with-broken-bytes"],
)
def test_what_cannot_be_decoded_is_still_refused(tmp_path, monkeypatch, data, code_page):
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: code_page)
    (tmp_path / "file.txt").write_bytes(data)

    for tool, args in ((Read, {}), (Edit, {"oldText": "", "newText": "more"})):
        result = tool({"cwd": str(tmp_path)}).execute({"path": "file.txt", **args})

        assert result.status == "error"
        assert "not a valid text file" in result.result
    assert (tmp_path / "file.txt").read_bytes() == data

    # The write tool replaces the whole file, whatever it was.
    result = Write({"cwd": str(tmp_path)}).execute({"path": "file.txt", "content": "姓名\n"})

    assert result.status == "success", result.result
    assert (tmp_path / "file.txt").read_text(encoding="utf-8") == "姓名\n"


def test_utf8_files_are_read_as_before(tmp_path):
    (tmp_path / "file.txt").write_bytes("\ufeff姓名\r\n张三\r\n".encode("utf-8"))

    result = Read({"cwd": str(tmp_path)}).execute({"path": "file.txt"})

    assert result.result == {"content": "1|姓名\n2|张三", "total_lines": 2, "start_line": 1, "output_lines": 2}
