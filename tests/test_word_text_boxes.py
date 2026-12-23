"""Text boxes in Word files are read once, after the paragraph that anchors them."""

import pytest

pytest.importorskip("docx")

from docx import Document
from docx.oxml import parse_xml

from agent.tools.read.read import Read
from common.office_text import docx_blocks, docx_text_plain

_NS = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
    "v": "urn:schemas-microsoft-com:vml",
}.items())


def _box(*lines):
    paragraphs = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in lines)
    return f"<w:txbxContent>{paragraphs}</w:txbxContent>"


def _vml(content):
    return f"<w:pict><v:shape><v:textbox>{content}</v:textbox></v:shape></w:pict>"


def _modern(content):
    """A box as Word 2010 and later save it: the shape, and a VML copy for older versions."""
    return (
        '<mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:anchor><a:graphic><a:graphicData>'
        f"<wps:wsp><wps:txbx>{content}</wps:txbx></wps:wsp>"
        "</a:graphicData></a:graphic></wp:anchor></w:drawing></mc:Choice>"
        f"<mc:Fallback>{_vml(content)}</mc:Fallback></mc:AlternateContent>"
    )


def _add(paragraph, shape, wrapper=None):
    run = f"<w:r>{shape}</w:r>"
    xml = f"<{wrapper}>{run}</{wrapper}>" if wrapper else run
    tag_end = xml.index(">")
    paragraph._p.append(parse_xml(f"{xml[:tag_end]} {_NS}{xml[tag_end:]}"))


def _read_all(document, tmp_path):
    """The lines from both readers, which must agree, and the read tool's content."""
    path = str(tmp_path / "flyer.docx")
    document.save(path)
    lines = "\n".join(docx_blocks(path)).split("\n")
    assert docx_text_plain(path).split("\n") == lines
    result = Read({"cwd": str(tmp_path)}).execute({"path": path})
    assert result.status == "success"
    return lines, result.result["content"]


@pytest.mark.parametrize("shape", [_modern, _vml])
def test_text_box_is_read_once_after_its_paragraph(tmp_path, shape):
    document = Document()
    _add(document.add_paragraph("Summer party"), shape(_box("Friday, 6 pm", "Bring a chair")))
    document.add_paragraph("See you there")

    lines, content = _read_all(document, tmp_path)
    assert lines == ["Summer party", "Friday, 6 pm", "Bring a chair", "See you there"]
    assert content.count("Friday, 6 pm") == 1


def test_text_box_in_a_table_cell_stays_in_its_cell(tmp_path):
    document = Document()
    table = document.add_table(1, 2)
    table.cell(0, 0).text = "When"
    table.cell(0, 1).text = "Party"
    _add(table.cell(0, 1).paragraphs[0], _modern(_box("Friday")))

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["When\tParty", "Friday"]


@pytest.mark.parametrize("wrapper, kept", [
    ("w:ins", True), ("w:moveTo", True), ("w:del", False), ("w:moveFrom", False),
])
def test_text_box_follows_tracked_changes(tmp_path, wrapper, kept):
    document = Document()
    _add(document.add_paragraph("Anchor"), _modern(_box("Friday")), wrapper)

    lines, _ = _read_all(document, tmp_path)
    assert lines == (["Anchor", "Friday"] if kept else ["Anchor"])
