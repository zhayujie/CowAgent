"""Text files in other encodings than UTF-8 are read as the text they hold, and
an edit saves them in the encoding they have.

Excel saves a CSV in the code page of the system, GBK on Chinese Windows, and so
do many programs that export bills and logs. The read and edit tools refused such
a file as "not a valid text file", and the knowledge import stored it as garbage.
"""

import codecs

import chardet
import pytest

from agent.knowledge.service import KnowledgeService
from agent.tools.edit.edit import Edit
from agent.tools.read.read import Read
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
def test_edit_keeps_the_byte_order_mark_and_the_line_endings(tmp_path, bom, encoding, ending):
    path = tmp_path / "file.csv"
    path.write_bytes(bom + CSV.replace("\n", ending).encode(encoding))
    row = "王五,财务部,8800\n"

    result = Edit({"cwd": str(tmp_path)}).execute({"path": "file.csv", "oldText": "", "newText": row})

    assert result.status == "success", result.result
    assert path.read_bytes() == bom + (CSV + row).replace("\n", ending).encode(encoding)


def test_edit_keeps_the_bytes_of_unchanged_lines(tmp_path, monkeypatch):
    # Shift_JIS has two codes for 髙. Windows writes FB FC, and Python EE E0.
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: "cp932")
    text = "氏名,部署,金額\n髙橋一郎,営業部,12000\n佐藤花子,開発部,9800\n"
    data = text.encode("cp932").replace(b"\xee\xe0", b"\xfb\xfc")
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


def test_edit_refuses_a_file_whose_encoding_is_not_certain(tmp_path, monkeypatch):
    monkeypatch.setattr(chardet, "detect", lambda data: {"encoding": "EUC-KR"})
    (tmp_path / "names.txt").write_bytes("黄磊\n".encode("gbk"))

    result = Edit({"cwd": str(tmp_path)}).execute({"path": "names.txt", "oldText": "", "newText": "李杰\n"})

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


@pytest.mark.parametrize(
    "text, encoding, new_text, missing",
    [
        (CSV, "gbk", "✅ 完成 ⚠ ✅", "'✅' (U+2705), '⚠' (U+26A0)"),
        ("Имя;Отдел\nИванов;Продажи\n", "cp1251", "中", "'中' (U+4E2D)"),
    ],
    ids=["gbk", "cp1251"],
)
def test_edit_names_the_characters_that_the_encoding_lacks(tmp_path, monkeypatch, text, encoding, new_text, missing):
    monkeypatch.setattr(text_encoding, "system_code_page", lambda: encoding)
    path = tmp_path / "file.csv"
    path.write_bytes(text.encode(encoding))

    result = Edit({"cwd": str(tmp_path)}).execute({"path": "file.csv", "oldText": "", "newText": new_text})

    assert result.status == "error"
    assert f"{encoding}, which has no {missing}." in result.result
    assert path.read_bytes() == text.encode(encoding)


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


def test_utf8_files_are_read_as_before(tmp_path):
    (tmp_path / "file.txt").write_bytes("\ufeff姓名\r\n张三\r\n".encode("utf-8"))

    result = Read({"cwd": str(tmp_path)}).execute({"path": "file.txt"})

    assert result.result == {"content": "1|姓名\n2|张三", "total_lines": 2, "start_line": 1, "output_lines": 2}
