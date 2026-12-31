"""The text of SmartArt graphics on PowerPoint slides, which is saved outside the slide, is read."""

import pytest

pytest.importorskip("pptx")

from pptx import Presentation
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI
from pptx.oxml import parse_xml
from pptx.util import Inches

from agent.tools.read.read import Read
from common.office_text import pptx_slides, pptx_slides_plain

_DGM = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
_NS = (
    f'xmlns:dgm="{_DGM}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)


def _point(model_id, *paragraphs, kind="node"):
    text = "".join(f"<a:p>{''.join(f'<a:r><a:t>{run}</a:t></a:r>' for run in runs)}</a:p>" for runs in paragraphs)
    return f'<dgm:pt modelId="{model_id}" type="{kind}"><dgm:t><a:bodyPr/>{text or "<a:p/>"}</dgm:t></dgm:pt>'


def _link(source, target, order, kind="parOf"):
    return f'<dgm:cxn modelId="{source}-{target}" type="{kind}" srcId="{source}" destId="{target}" srcOrd="{order}"/>'


# "Test" was added last and moved between the other two; its details are below it.
_MODEL = (
    f"<dgm:dataModel {_NS}><dgm:ptLst>"
    + _point("0", kind="doc")
    + _point("1", ["Pl", "an"])
    + _point("3", ["Ship"])
    + _point("21", ["Unit"], ["Live"])
    + _point("2", ["Test"])
    + _point("9", kind="sibTrans")
    + _point("8", kind="pres")
    + "</dgm:ptLst><dgm:cxnLst>"
    + _link("0", "3", 2) + _link("0", "1", 0) + _link("0", "2", 1) + _link("2", "21", 0)
    + _link("1", "8", 0, kind="presOf")
    + "</dgm:cxnLst></dgm:dataModel>"
)


def _save(tmp_path, model=_MODEL):
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, Inches(6), Inches(1)).text = "Before"
    rel_id = "rId99"
    if model is not None:
        part = Part(PackURI("/ppt/diagrams/data1.xml"),
                    "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml",
                    presentation.part.package, model.encode())
        rel_id = slide.part.relate_to(
            part, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramData")
    slide.shapes._spTree.append(parse_xml(
        f'<p:graphicFrame {_NS}><p:nvGraphicFramePr><p:cNvPr id="9" name="Diagram"/><p:cNvGraphicFramePr/><p:nvPr/>'
        '</p:nvGraphicFramePr><p:xfrm><a:off x="0" y="0"/><a:ext cx="9" cy="9"/></p:xfrm><a:graphic>'
        f'<a:graphicData uri="{_DGM}"><dgm:relIds r:dm="{rel_id}"/></a:graphicData></a:graphic></p:graphicFrame>'
    ))
    slide.shapes.add_textbox(0, Inches(3), Inches(6), Inches(1)).text = "After"
    path = str(tmp_path / "process.pptx")
    presentation.save(path)
    return path


@pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])
def test_smartart_is_read_in_its_order(tmp_path, read):
    assert read(_save(tmp_path)) == [["Before", "Plan", "Test", "Unit", "Live", "Ship", "After"]]


def test_read_tool_returns_smartart_text(tmp_path):
    result = Read({"cwd": str(tmp_path)}).execute({"path": _save(tmp_path)})

    assert "2|Before\n3|Plan\n4|Test\n5|Unit\n6|Live\n7|Ship\n8|After" in result.result["content"]


@pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])
@pytest.mark.parametrize("model", [None, "<broken"])
def test_smartart_without_readable_data_leaves_the_slide(tmp_path, read, model):
    assert read(_save(tmp_path, model)) == [["Before", "After"]]
