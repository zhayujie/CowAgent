"""Macro-enabled Word, Excel and PowerPoint files (.docm/.xlsm/.pptm) in the read tool.

They are the same zip packages as .docx/.xlsx/.pptx with a different main
content type and a VBA part, but the read tool did not list their suffixes as
Office files and read them as text: "File is not a valid text file (encoding
error)". python-docx also refuses a .docm by its content type alone, so Word
falls back to the standard-library reader. Macros are never run.
"""
import zipfile

import pytest

from agent.tools.read.read import Read

_MACRO_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml":
        "application/vnd.ms-word.document.macroEnabled.main+xml",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml":
        "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml":
        "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml",
}

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_MINIMAL_DOCM = {
    "[Content_Types].xml": (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.ms-word.document.macroEnabled.main+xml"/>'
        "</Types>"
    ),
    "_rels/.rels": (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Target="word/document.xml" Type="http://schemas.openxmlformats.org'
        '/officeDocument/2006/relationships/officeDocument"/>'
        "</Relationships>"
    ),
    "word/document.xml": (
        f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{_W}"><w:body>'
        "<w:p><w:r><w:t>Quarterly macro report</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>第二段</w:t></w:r></w:p>"
        "</w:body></w:document>"
    ),
}


def _write_package(path, parts):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)


def _as_macro_enabled(source, target):
    """Copy a package saved by python-docx/openpyxl/python-pptx, giving it the
    macro-enabled main content type Word, Excel and PowerPoint write."""
    with zipfile.ZipFile(source) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    types = parts["[Content_Types].xml"].decode("utf-8")
    for plain, macro in _MACRO_TYPES.items():
        types = types.replace(plain, macro)
    parts["[Content_Types].xml"] = types.encode("utf-8")
    _write_package(target, parts)


def _read(tmp_path, name):
    result = Read({"cwd": str(tmp_path)}).execute({"path": name})
    assert result.status == "success", result.result
    return result.result["content"]


def test_docm_is_read_as_a_word_document(tmp_path):
    # Runs with or without python-docx: without it the standard-library reader
    # is used anyway, with it the refusal of the .docm content type falls back to it.
    _write_package(tmp_path / "report.docm", _MINIMAL_DOCM)

    assert _read(tmp_path, "report.docm") == "1|Quarterly macro report\n2|第二段"


def test_docm_reads_like_the_same_docx_when_python_docx_is_installed(tmp_path):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("Before the table")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Region"
    table.rows[0].cells[1].text = "42"
    document.save(tmp_path / "report.docx")
    _as_macro_enabled(tmp_path / "report.docx", tmp_path / "report.docm")

    with pytest.raises(ValueError, match="not a Word file"):
        docx.Document(str(tmp_path / "report.docm"))
    assert _read(tmp_path, "report.docm") == _read(tmp_path, "report.docx")
    assert "Region\t42" in _read(tmp_path, "report.docm")


def test_xlsm_is_read_as_a_workbook(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    workbook.active.title = "Budget"
    workbook.active.append(["Item", "Cost"])
    workbook.active.append(["Licences", 120])
    workbook.save(tmp_path / "budget.xlsx")
    _as_macro_enabled(tmp_path / "budget.xlsx", tmp_path / "budget.xlsm")

    assert _read(tmp_path, "budget.xlsm") == "1|--- Sheet: Budget ---\n2|Item\tCost\n3|Licences\t120"


def test_pptm_is_read_as_a_presentation(tmp_path):
    pptx = pytest.importorskip("pptx")
    presentation = pptx.Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[1]).shapes.title.text = "Macro deck"
    presentation.save(tmp_path / "deck.pptx")
    _as_macro_enabled(tmp_path / "deck.pptx", tmp_path / "deck.pptm")

    assert _read(tmp_path, "deck.pptm") == "1|--- Slide 1 ---\n2|Macro deck"


def test_a_package_that_is_not_word_keeps_python_docx_error(tmp_path):
    pytest.importorskip("docx")
    openpyxl = pytest.importorskip("openpyxl")
    openpyxl.Workbook().save(tmp_path / "sheet.docx")

    result = Read({"cwd": str(tmp_path)}).execute({"path": "sheet.docx"})

    assert result.status == "error"
    assert "is not a Word file" in result.result
