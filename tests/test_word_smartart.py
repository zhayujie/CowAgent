"""The text of SmartArt graphics in Word files, which is saved outside the document, is read."""

import pytest

pytest.importorskip("docx")

import docx
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from agent.tools.read.read import Read
from common.office_text import docx_blocks, docx_text_plain

_DGM = "http://schemas.openxmlformats.org/drawingml/2006/diagram"


def _point(model_id, text="", kind="node"):
    return (f'<dgm:pt modelId="{model_id}" type="{kind}"><dgm:t><a:bodyPr/>'
            f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p></dgm:t></dgm:pt>")


# "Test" was added last and moved between the other two.
_MODEL = (
    f'<dgm:dataModel xmlns:dgm="{_DGM}" {nsdecls("a")}><dgm:ptLst>'
    + _point("0", kind="doc") + _point("1", "Plan") + _point("3", "Ship") + _point("2", "Test")
    + "</dgm:ptLst><dgm:cxnLst>"
    + "".join(f'<dgm:cxn modelId="c{to}" srcId="0" destId="{to}" srcOrd="{order}"/>'
              for to, order in (("3", 2), ("1", 0), ("2", 1)))
    + "</dgm:cxnLst></dgm:dataModel>"
)


def _add_smartart(document, paragraph, model=_MODEL):
    rel_id = "rId99"
    if model is not None:
        part = Part(PackURI("/word/diagrams/data1.xml"),
                    "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml",
                    model.encode(), document.part.package)
        rel_id = document.part.relate_to(
            part, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramData")
    paragraph._p.append(parse_xml(
        f'<w:r {nsdecls("w", "wp", "a", "r")} xmlns:dgm="{_DGM}"><w:drawing><wp:inline><wp:extent cx="9" cy="9"/>'
        f'<wp:docPr id="1" name="Diagram"/><a:graphic><a:graphicData uri="{_DGM}"><dgm:relIds r:dm="{rel_id}"/>'
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
    ))


def _lines(path):
    lines = "\n".join(docx_blocks(path)).split("\n")
    assert docx_text_plain(path).split("\n") == lines
    return lines


def _save(tmp_path, model=_MODEL):
    document = docx.Document()
    _add_smartart(document, document.add_paragraph("Before"), model)
    document.add_paragraph("After")
    path = str(tmp_path / "process.docx")
    document.save(path)
    return path


def test_smartart_follows_its_paragraph_in_its_order(tmp_path):
    assert _lines(_save(tmp_path)) == ["Before", "Plan", "Test", "Ship", "After"]


def test_smartart_in_a_table_cell_stays_in_the_cell(tmp_path):
    document = docx.Document()
    cells = document.add_table(rows=1, cols=2).rows[0].cells
    _add_smartart(document, cells[0].paragraphs[0])
    cells[1].text = "Right"
    path = str(tmp_path / "cell.docx")
    document.save(path)

    assert _lines(path) == ["", "Plan", "Test", "Ship\tRight"]


def test_read_tool_returns_smartart_text(tmp_path):
    result = Read({"cwd": str(tmp_path)}).execute({"path": _save(tmp_path)})

    assert "Before\n2|Plan\n3|Test\n4|Ship\n5|After" in result.result["content"]


@pytest.mark.parametrize("model", [None, "<broken"])
def test_smartart_without_readable_data_leaves_the_document(tmp_path, model):
    assert _lines(_save(tmp_path, model)) == ["Before", "After"]
