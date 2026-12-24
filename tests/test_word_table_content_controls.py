"""Word table rows and cells that sit inside a content control.

Word wraps the whole w:tc or w:tr in w:sdt when a control covers a full cell
or row, as form templates and repeating sections do.
"""

import pytest

pytest.importorskip("docx")

from docx import Document
from docx.oxml import OxmlElement

from agent.tools.read.read import Read
from common.office_text import docx_blocks, docx_text_plain


def _wrap(element):
    control = OxmlElement("w:sdt")
    control.append(OxmlElement("w:sdtPr"))
    content = OxmlElement("w:sdtContent")
    control.append(content)
    element.addprevious(control)
    content.append(element)
    return control


def _table(document, rows):
    table = document.add_table(len(rows), len(rows[0]))
    for row, values in zip(table.rows, rows):
        for cell, value in zip(row.cells, values):
            cell.text = value
    return table


def _both_readers(document, tmp_path):
    path = str(tmp_path / "form.docx")
    document.save(path)
    result = Read({"cwd": str(tmp_path)}).execute({"path": path})
    assert result.status == "success"
    blocks = docx_blocks(path)
    for line in "\n".join(blocks).split("\n"):
        assert line in result.result["content"]
    return blocks, docx_text_plain(path).split("\n")


@pytest.mark.parametrize("depth", [1, 2])
def test_cell_in_a_content_control(tmp_path, depth):
    document = Document()
    table = _table(document, [["Name", "Alice", "Zurich"], ["Phone", "123", "Bern"]])
    element = table.cell(0, 1)._tc
    for _ in range(depth):
        element = _wrap(element)

    expected = ["Name\tAlice\tZurich", "Phone\t123\tBern"]
    blocks, plain = _both_readers(document, tmp_path)
    assert blocks == expected
    assert plain == expected


def test_rows_in_a_content_control_with_a_wrapped_cell(tmp_path):
    document = Document()
    table = _table(document, [["Item", "Qty"], ["Pen", "3"], ["Ink", "1"], ["Total", "4"]])
    _wrap(table.cell(1, 1)._tc)
    first, second = table.rows[1]._tr, table.rows[2]._tr
    _wrap(first)
    first.addnext(second)

    expected = ["Item\tQty", "Pen\t3", "Ink\t1", "Total\t4"]
    blocks, plain = _both_readers(document, tmp_path)
    assert blocks == expected
    assert plain == expected


def test_wrapped_cell_in_a_nested_table(tmp_path):
    document = Document()
    outer = _table(document, [["Left", ""]]).cell(0, 1)
    inner = outer.add_table(1, 2)
    inner.cell(0, 0).text = "City"
    inner.cell(0, 1).text = "Basel"
    _wrap(inner.cell(0, 1)._tc)
    _wrap(outer._tc)

    blocks, plain = _both_readers(document, tmp_path)
    assert "City\tBasel" in blocks[0].split("\n")
    assert "City\tBasel" in plain


def test_vertically_merged_cell_keeps_its_place_next_to_a_wrapped_cell(tmp_path):
    document = Document()
    table = _table(document, [["Group", "One"], ["", "Two"]])
    table.cell(0, 0).merge(table.cell(1, 0)).text = "Group"
    _wrap(table.rows[1]._tr.tc_lst[1])

    blocks, _ = _both_readers(document, tmp_path)
    assert blocks == ["Group\tOne", "\tTwo"]


def test_empty_content_control_in_a_table_is_skipped(tmp_path):
    document = Document()
    table = _table(document, [["A", "B"]])
    table._tbl.append(OxmlElement("w:sdt"))

    blocks, plain = _both_readers(document, tmp_path)
    assert blocks == plain == ["A\tB"]
