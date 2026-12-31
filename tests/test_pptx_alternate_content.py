"""PowerPoint shapes saved in two versions, as those with an equation are, are read once."""

import pytest

pytest.importorskip("pptx")

from pptx import Presentation
from pptx.oxml import parse_xml
from pptx.util import Inches

from agent.tools.read.read import Read
from common.office_text import pptx_slides, pptx_slides_plain

_NS = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "a14": "http://schemas.microsoft.com/office/drawing/2010/main",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "p14": "http://schemas.microsoft.com/office/powerpoint/2010/main",
    "cx1": "http://schemas.microsoft.com/office/drawing/2015/9/8/chartex",
}.items())

_EQUATION = "<a14:m><m:oMath><m:r><m:t>E</m:t></m:r></m:oMath></a14:m>"


_GEOMETRY = '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'


def _shape(*paragraphs, properties='<p:cNvSpPr txBox="1"/>', geometry=_GEOMETRY):
    body = "".join(f"<a:p>{paragraph}</a:p>" for paragraph in paragraphs)
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="9" name="Box"/>'
        f"{properties}<p:nvPr/></p:nvSpPr><p:spPr>{geometry}</p:spPr>"
        f"<p:txBody><a:bodyPr/>{body}</p:txBody></p:sp>"
    )


def _run(text):
    return f"<a:r><a:t>{text}</a:t></a:r>"


_GROUP = (
    '<p:grpSp><p:nvGrpSpPr><p:cNvPr id="8" name="Group"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    "<p:grpSpPr/>{}</p:grpSp>"
)


def _chart():
    return (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="9" name="Chart"/><p:cNvGraphicFramePr/><p:nvPr/>'
        '</p:nvGraphicFramePr><p:xfrm><a:off x="0" y="0"/><a:ext cx="9" cy="9"/></p:xfrm><a:graphic>'
        '<a:graphicData uri="http://schemas.microsoft.com/office/drawing/2014/chartex"/></a:graphic></p:graphicFrame>'
    )


def _save(tmp_path, content, grouped=False):
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, Inches(6), Inches(1)).text = "Before"
    parent = slide.shapes.add_group_shape() if grouped else slide.shapes
    parent._element.append(parse_xml(f"<mc:AlternateContent {_NS}>{content}</mc:AlternateContent>"))
    slide.shapes.add_textbox(0, Inches(3), Inches(6), Inches(1)).text = "After"
    path = tmp_path / "slides.pptx"
    presentation.save(path)
    return path


@pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])
@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("fallback", [_run(" "), _run("The energy is"), ""])
def test_text_next_to_an_equation_is_read_once(tmp_path, read, grouped, fallback):
    choice = _shape(_run("The energy is ") + _EQUATION, _run("for a body at rest"))
    path = _save(
        tmp_path,
        f'<mc:Choice Requires="a14">{choice}</mc:Choice><mc:Fallback>{_shape(fallback)}</mc:Fallback>',
        grouped,
    )

    assert read(path) == [["Before", "The energy is", "for a body at rest", "After"]]


@pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])
def test_notice_for_older_versions_is_not_read(tmp_path, read):
    notice = _shape(_run("This chart isn't available in your version of PowerPoint."))
    path = _save(
        tmp_path,
        f'<mc:Choice Requires="cx1">{_chart()}</mc:Choice><mc:Fallback>{notice}</mc:Fallback>',
    )

    assert read(path) == [["Before", "After"]]


@pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])
@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("wrapper", ["{}", _GROUP])
def test_ink_does_not_stop_the_read(tmp_path, read, grouped, wrapper):
    ink = wrapper.format("<p:contentPart/>")
    picture = wrapper.format(_shape(_run(" ")))
    path = _save(
        tmp_path,
        f'<mc:Choice Requires="p14">{ink}</mc:Choice><mc:Fallback>{picture}</mc:Fallback>',
        grouped,
    )

    assert read(path) == [["Before", "After"]]


@pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])
def test_shape_without_geometry_is_read(tmp_path, read):
    shape = _shape(_run("Plain"), properties="<p:cNvSpPr/>", geometry="")

    assert read(_save(tmp_path, f'<mc:Choice Requires="a14">{shape}</mc:Choice>')) == [["Before", "Plain", "After"]]


@pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])
@pytest.mark.parametrize("content, expected", [
    # The first version is the newest.
    (f'<mc:Choice Requires="a14">{_shape(_run("New"))}</mc:Choice>'
     f'<mc:Choice Requires="a14">{_shape(_run("Old"))}</mc:Choice>', ["New"]),
    (f"<mc:Fallback>{_shape(_run('Only'))}</mc:Fallback>", ["Only"]),
    ('<mc:Choice Requires="a14"><mc:AlternateContent>'
     f'<mc:Choice Requires="a14">{_shape(_run("Inner"))}</mc:Choice>'
     f"<mc:Fallback>{_shape(_run('Inner'))}</mc:Fallback></mc:AlternateContent></mc:Choice>", ["Inner"]),
    ("", []),
    # Text that only the older version has is kept.
    (f"<mc:Choice Requires='p14'><p:contentPart/></mc:Choice><mc:Fallback>{_shape(_run('Older'))}</mc:Fallback>",
     ["Older"]),
    (f"<mc:Choice Requires='a14'>{_shape(_EQUATION)}</mc:Choice><mc:Fallback>{_shape(_run('E=mc2'))}</mc:Fallback>",
     ["E=mc2"]),
    # A shape that python-pptx cannot parse.
    ("<mc:Choice Requires='a14'><p:graphicFrame/></mc:Choice>", []),
])
def test_other_forms(tmp_path, read, content, expected):
    assert read(_save(tmp_path, content)) == [["Before", *expected, "After"]]


@pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])
def test_older_version_of_an_equation_inside_a_sentence_is_read(tmp_path, read):
    versions = (f'<mc:AlternateContent><mc:Choice Requires="a14">{_EQUATION}</mc:Choice>'
                f"<mc:Fallback>{_run('E=mc2')}</mc:Fallback></mc:AlternateContent>")
    shape = _shape(_run("Energy ") + versions + _run(" at rest"))

    assert read(_save(tmp_path, f'<mc:Choice Requires="a14">{shape}</mc:Choice>')) == [
        ["Before", "Energy E=mc2 at rest", "After"]]


def test_read_tool_returns_text_next_to_an_equation(tmp_path):
    choice = _shape(_run("The energy is ") + _EQUATION)
    path = _save(tmp_path, f'<mc:Choice Requires="a14">{choice}</mc:Choice>'
                           f"<mc:Fallback>{_shape(_run(' '))}</mc:Fallback>")

    result = Read({"cwd": str(tmp_path)}).execute({"path": str(path)})

    assert result.status == "success", result.result
    assert "The energy is" in result.result["content"]
