"""Speaker notes of PowerPoint slides, which are saved outside the slide, are read under their own heading."""

import zipfile

import pytest

pytest.importorskip("pptx")

from pptx import Presentation
from pptx.oxml import parse_xml
from pptx.util import Inches

from agent.tools.read.read import Read
from agent.tools.web_fetch.web_fetch import WebFetch
from common.office_text import pptx_slides, pptx_slides_plain

_HEADING = "--- Speaker notes ---"
_NS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
_both_readers = pytest.mark.parametrize("read", [pptx_slides, pptx_slides_plain])


def _deck(*slides):
    """A presentation with one slide per (text, notes) pair. Notes of None leave the slide without a notes part."""
    presentation = Presentation()
    for text, notes in slides:
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        if text:
            slide.shapes.add_textbox(0, 0, Inches(6), Inches(1)).text = text
        if notes is not None:
            slide.notes_slide.notes_text_frame.text = notes
    return presentation


def _save(presentation, tmp_path):
    path = str(tmp_path / "deck.pptx")
    presentation.save(path)
    return path


def _replace_notes_part(path, data):
    """Write *data* as the notes part of the deck at *path*, or leave the part out when *data* is None."""
    with zipfile.ZipFile(path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    notes = [name for name in parts if name.startswith("ppt/notesSlides/notesSlide")]
    assert notes
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in parts.items():
            if name not in notes:
                archive.writestr(name, content)
            elif data is not None:
                archive.writestr(name, data)


@_both_readers
def test_notes_follow_the_text_of_their_slide(tmp_path, read):
    path = _save(_deck(("Budget", "Say it is 40k.\nPause here."), ("Plan", None), ("Team", "Thank Ana.")), tmp_path)

    assert read(path) == [
        ["Budget", _HEADING, "Say it is 40k.", "Pause here."],
        ["Plan"],
        ["Team", _HEADING, "Thank Ana."],
    ]


@_both_readers
def test_notes_stay_with_their_slide_when_slides_are_moved(tmp_path, read):
    presentation = _deck(("First", "Note one"), ("Second", "Note two"))
    ids = presentation.slides._sldIdLst
    ids.insert(0, ids[-1])

    assert read(_save(presentation, tmp_path)) == [
        ["Second", _HEADING, "Note two"],
        ["First", _HEADING, "Note one"],
    ]


@_both_readers
@pytest.mark.parametrize("notes", [None, "", " \n "])
def test_slide_without_notes_reads_as_before(tmp_path, read, notes):
    assert read(_save(_deck(("Budget", notes)), tmp_path)) == [["Budget"]]


@_both_readers
@pytest.mark.parametrize("notes", ["", "Real note"])
def test_header_date_footer_and_slide_number_are_not_notes(tmp_path, read, notes):
    presentation = _deck(("Budget", notes))
    shapes = presentation.slides[0].notes_slide.shapes
    # Some decks saved by PowerPoint have the slide number in a shape that is not a placeholder.
    for number, kind in enumerate(("hdr", "dt", "ftr", "sldNum", None), 50):
        placeholder = f'<p:ph type="{kind}" sz="quarter" idx="{number}"/>' if kind else ""
        shapes._spTree.append(parse_xml(
            f'<p:sp {_NS}><p:nvSpPr><p:cNvPr id="{number}" name="{kind}"/><p:cNvSpPr/>'
            f'<p:nvPr>{placeholder}</p:nvPr></p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:p><a:fld id="{{0}}" type="slidenum"><a:t>{kind} text</a:t></a:fld></a:p>'
            "</p:txBody></p:sp>"
        ))

    assert read(_save(presentation, tmp_path)) == [["Budget"] + ([_HEADING, notes] if notes else [])]


@_both_readers
@pytest.mark.parametrize("data", [None, b"<broken"])
def test_missing_or_broken_notes_part_leaves_the_slide(tmp_path, read, data):
    path = _save(_deck(("Budget", "Lost note")), tmp_path)
    _replace_notes_part(path, data)

    assert read(path) == [["Budget"]]


def test_read_tool_returns_notes(tmp_path):
    path = _save(_deck(("Budget", "Say it is 40k."), ("Plan", None)), tmp_path)

    result = Read({"cwd": str(tmp_path)}).execute({"path": path})

    assert result.status == "success"
    assert result.result["content"] == (
        f"1|--- Slide 1 ---\n2|Budget\n3|{_HEADING}\n4|Say it is 40k.\n5|--- Slide 2 ---\n6|Plan"
    )


def test_web_fetch_returns_notes_also_of_a_slide_without_text(tmp_path):
    path = _save(_deck(("Budget", "Say it is 40k."), ("", "Only a picture here."), ("", None)), tmp_path)

    assert WebFetch()._parse_ppt(path) == (
        f"--- Slide 1/3 ---\nBudget\n{_HEADING}\nSay it is 40k.\n\n"
        f"--- Slide 2/3 ---\n{_HEADING}\nOnly a picture here."
    )
