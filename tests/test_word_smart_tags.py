"""Text that Word wraps in smart tags or text direction marks is read in its place."""

import pytest

from agent.tools.read.read import Read
from common.office_text import docx_text_plain, iter_docx_body_text


def _wrap(element, tag):
    from docx.oxml import OxmlElement

    wrapper = OxmlElement(tag)
    element.addprevious(wrapper)
    wrapper.append(element)
    return wrapper


@pytest.mark.parametrize("tags", [
    ("w:smartTag",),
    ("w:smartTag", "w:smartTag"),
    ("w:ins", "w:smartTag"),
    ("w:customXml",),
    ("w:dir",),
    ("w:bdo",),
])
@pytest.mark.parametrize("in_table", [False, True])
def test_wrapped_text_is_read_in_its_place(tmp_path, tags, in_table):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    paragraph = (document.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
                 if in_table else document.add_paragraph())
    paragraph.add_run("Our office in ")
    element = paragraph.add_run("Zurich")._r
    for tag in tags:
        element = _wrap(element, tag)
    paragraph.add_run(" is open.")
    path = tmp_path / "letter.docx"
    document.save(path)

    document = docx.Document(path)
    original = document.element.xml
    assert list(iter_docx_body_text(document)) == ["Our office in Zurich is open."]
    assert document.element.xml == original
    assert docx_text_plain(path) == "Our office in Zurich is open."

    result = Read({"cwd": str(tmp_path)}).execute({"path": str(path)})
    assert result.status == "success", result.result
    assert "Our office in Zurich is open." in result.result["content"]


def test_smart_tag_in_a_link_or_moved_away_text(tmp_path):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    link = document.add_paragraph("See ")
    _wrap(_wrap(link.add_run("Zurich")._r, "w:smartTag"), "w:hyperlink")
    moved = document.add_paragraph("Kept")
    _wrap(_wrap(moved.add_run(" Geneva")._r, "w:smartTag"), "w:moveFrom")

    assert list(iter_docx_body_text(document)) == ["See Zurich", "Kept"]
