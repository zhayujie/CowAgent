"""Footnotes and endnotes in Word files are read, with a mark where the text refers to them."""

import zipfile

import pytest

pytest.importorskip("docx")

from docx import Document
from docx.oxml import parse_xml

from agent.tools.read.read import Read
from common.office_text import docx_blocks, docx_text_plain

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
# Word puts these two in every notes part. They are the line above the notes, not notes.
_SEPARATORS = (
    '<w:{kind} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:{kind}>'
    '<w:{kind} w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:{kind}>'
)


def _refer(paragraph, note_id, kind="footnote", wrapper=None):
    run = f'<w:r {_W}><w:{kind}Reference w:id="{note_id}"/></w:r>'
    paragraph._p.append(parse_xml(f"<w:{wrapper} {_W}>{run}</w:{wrapper}>" if wrapper else run))


def _notes(kind, notes):
    body = "".join(
        f'<w:{kind} w:id="{note_id}">'
        + "".join(f"<w:p><w:r><w:{kind}Ref/></w:r><w:r><w:t xml:space=\"preserve\"> {line}</w:t></w:r></w:p>"
                  for line in lines)
        + f"</w:{kind}>"
        for note_id, lines in notes.items()
    )
    return f"<w:{kind}s {_W}>{_SEPARATORS.format(kind=kind)}{body}</w:{kind}s>"


def _read_all(document, tmp_path, **parts):
    """The lines from both readers, which must agree, and the read tool's content."""
    path = str(tmp_path / "contract.docx")
    document.save(path)
    with zipfile.ZipFile(path, "a") as archive:
        for kind, notes in parts.items():
            archive.writestr(f"word/{kind}s.xml", _notes(kind, notes))
    lines = "\n".join(docx_blocks(path)).split("\n")
    assert docx_text_plain(path).split("\n") == lines
    result = Read({"cwd": str(tmp_path)}).execute({"path": path})
    assert result.status == "success"
    return [line.strip() for line in lines], result.result["content"]


def test_footnotes_are_marked_in_the_text_and_listed_after_it(tmp_path):
    document = Document()
    first = document.add_paragraph("The supplier pays a penalty")
    _refer(first, 7)
    first.add_run(" for late delivery.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Setup"
    table.cell(0, 1).text = "500"
    _refer(table.cell(0, 1).paragraphs[0], 3)

    # The notes part is in another order than the text, and ids are not the printed numbers.
    lines, content = _read_all(document, tmp_path, footnote={
        3: ["Excluding VAT."],
        7: ["Only after 30 days.", "Force majeure is excluded."],
    })
    assert lines == [
        "The supplier pays a penalty[^1] for late delivery.",
        "Setup\t500[^2]",
        "[^1]: Only after 30 days.",
        "Force majeure is excluded.",
        "[^2]: Excluding VAT.",
    ]
    assert "Only after 30 days." in content


def test_endnotes_have_their_own_numbers(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Sales doubled")
    _refer(paragraph, 1)
    _refer(paragraph, 1, kind="endnote")

    lines, _ = _read_all(document, tmp_path, footnote={1: ["Unaudited."]}, endnote={1: ["Annual report 2025."]})
    assert lines == ["Sales doubled[^1][^e1]", "[^1]: Unaudited.", "[^e1]: Annual report 2025."]


def test_note_of_a_tracked_deletion_is_left_out(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Price is fixed")
    _refer(paragraph, 1, wrapper="del")
    _refer(paragraph, 2, wrapper="ins")

    lines, _ = _read_all(document, tmp_path, footnote={1: ["Old note."], 2: ["New note."]})
    assert lines == ["Price is fixed[^1]", "[^1]: New note."]


def test_reference_without_a_note_changes_nothing(tmp_path):
    document = Document()
    _refer(document.add_paragraph("Plain text"), 5)

    assert _read_all(document, tmp_path)[0] == ["Plain text"]
    assert _read_all(document, tmp_path, footnote={1: ["Not referred to."]})[0] == ["Plain text"]
