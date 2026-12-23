"""Text files in other encodings than UTF-8 are read as the text they hold.

Excel saves a CSV in the code page of the system, GBK on Chinese Windows, and so
do many programs that export bills and logs. The read tool refused such a file
as "not a valid text file", and the knowledge import stored it as garbage.
"""

import pytest

from agent.knowledge.service import KnowledgeService
from agent.tools.read.read import Read
from common import text_encoding

CSV = "姓名,部门,工资\n张三,研发部,12000\n李四,市场部,9800\n"
MOSTLY_ASCII = "id,name,price,city\n" + "".join(
    f"{i},item{i},{i * 3}.50,{'北京' if i % 7 == 0 else 'NY'}\n" for i in range(1, 60)
)
TEXTS = {
    "gbk-csv": (CSV, "gbk", "gb18030"),
    "gbk-one-word": ("name=测试\nport=8080\n", "gbk", "gb18030"),
    "gbk-mostly-ascii": (MOSTLY_ASCII, "gbk", "gb18030"),
    "gbk-after-100-kb-of-ascii": (("x" * 99 + "\n") * 1000 + "备注：完成\n", "gbk", "gb18030"),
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
    "data",
    [
        b"\x7fELF\x02\x01\x01\x00\x00\x00\xb8\xc0\xb0\xa1",
        "Gr\u00f6\u00dfe;stra\u00dfe\nna\u00efve;caf\u00e9\n".encode("cp1252"),
    ],
    ids=["binary", "western-text-without-a-hint"],
)
def test_read_still_refuses_what_it_cannot_decode(tmp_path, data):
    (tmp_path / "file.txt").write_bytes(data)

    result = Read({"cwd": str(tmp_path)}).execute({"path": "file.txt"})

    assert result.status == "error"
    assert "not a valid text file" in result.result


def test_utf8_files_are_read_as_before(tmp_path):
    (tmp_path / "file.txt").write_bytes("\ufeff姓名\r\n张三\r\n".encode("utf-8"))

    result = Read({"cwd": str(tmp_path)}).execute({"path": "file.txt"})

    assert result.result == {"content": "1|姓名\n2|张三", "total_lines": 2, "start_line": 1, "output_lines": 2}
