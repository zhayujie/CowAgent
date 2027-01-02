"""mc:AlternateContent inside Word paragraphs reads only the chosen branch."""

import zipfile

import pytest

pytest.importorskip("docx")

from docx import Document
from docx.oxml import parse_xml

from agent.tools.read.read import Read
from common.office_text import docx_blocks, docx_text_plain

_NS = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "w14": "http://schemas.microsoft.com/office/word/2010/wordml",
    "v": "urn:schemas-microsoft-com:vml",
}.items())


def _append(parent, xml):
    tag_end = xml.index(">")
    parent.append(parse_xml(f"{xml[:tag_end]} {_NS}{xml[tag_end:]}"))


def _read_all(document, tmp_path, footnotes=None):
    """Lines from both DOCX readers, which must agree, and the read tool output."""
    path = str(tmp_path / "alternate.docx")
    document.save(path)
    if footnotes:
        notes_xml = (
            '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            + "".join(
                f'<w:footnote w:id="{note_id}"><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:footnote>'
                for note_id, text in footnotes.items()
            )
            + "</w:footnotes>"
        )
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr("word/footnotes.xml", notes_xml)
    lines = "\n".join(docx_blocks(path)).split("\n")
    assert docx_text_plain(path).split("\n") == lines
    result = Read({"cwd": str(tmp_path)}).execute({"path": path})
    assert result.status == "success"
    return lines, result.result["content"]


def test_paragraph_alternate_content_reads_choice_once_without_fallback(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Status: ")
    _append(
        paragraph._p,
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w14"><w:r><w:t>Approved</w:t></w:r></mc:Choice>'
        "<mc:Fallback><w:r><w:t>Approved</w:t></w:r></mc:Fallback>"
        "</mc:AlternateContent>",
    )

    lines, content = _read_all(document, tmp_path)
    assert lines == ["Status: Approved"]
    assert content.count("Approved") == 1


def test_run_alternate_content_reads_choice_and_skips_fallback_nodes(tmp_path):
    document = Document()
    paragraph = document.add_paragraph()
    _append(
        paragraph._p,
        "<w:r>"
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w14"><w:t>Modern</w:t></mc:Choice>'
        "<mc:Fallback><w:t>Legacy</w:t><w:tab/><w:br/></mc:Fallback>"
        "</mc:AlternateContent>"
        "</w:r>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Modern"]


def test_non_textbox_fallback_run_is_not_leaked(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Figure 1")
    _append(
        paragraph._p,
        "<w:r>"
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w14"><w:drawing/></mc:Choice>'
        "<mc:Fallback><w:pict><v:shape><w:r><w:t>Legacy notice</w:t></w:r></v:shape></w:pict></mc:Fallback>"
        "</mc:AlternateContent>"
        "</w:r>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Figure 1"]


def test_multiple_choices_keep_only_the_first_choice(tmp_path):
    document = Document()
    paragraph = document.add_paragraph()
    _append(
        paragraph._p,
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w15"><w:r><w:t>Newest</w:t></w:r></mc:Choice>'
        '<mc:Choice Requires="w14"><w:r><w:t>Older</w:t></w:r></mc:Choice>'
        "<mc:Fallback><w:r><w:t>Legacy</w:t></w:r></mc:Fallback>"
        "</mc:AlternateContent>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Newest"]


def test_empty_choice_does_not_fall_back_to_fallback(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Keep")
    _append(
        paragraph._p,
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w14"/>'
        "<mc:Fallback><w:r><w:t>Stale</w:t></w:r></mc:Fallback>"
        "</mc:AlternateContent>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Keep"]


def test_fallback_only_alternate_content_is_read(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Note: ")
    _append(
        paragraph._p,
        "<mc:AlternateContent>"
        "<mc:Fallback><w:r><w:t>Fallback only</w:t></w:r></mc:Fallback>"
        "</mc:AlternateContent>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Note: Fallback only"]


def test_alternate_content_inside_tracked_deletion_is_skipped(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Visible")
    _append(
        paragraph._p,
        '<w:del w:id="1" w:author="Reviewer">'
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w14"><w:r><w:t>Deleted</w:t></w:r></mc:Choice>'
        "<mc:Fallback><w:r><w:t>Deleted fallback</w:t></w:r></mc:Fallback>"
        "</mc:AlternateContent>"
        "</w:del>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Visible"]


def test_nested_tracked_insertion_inside_alternate_content(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Total: ")
    _append(
        paragraph._p,
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w14">'
        '<w:ins w:id="1" w:author="Reviewer"><w:r><w:t>100</w:t></w:r></w:ins>'
        "</mc:Choice>"
        "<mc:Fallback>"
        '<w:ins w:id="2" w:author="Reviewer"><w:r><w:t>99</w:t></w:r></w:ins>'
        "</mc:Fallback>"
        "</mc:AlternateContent>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Total: 100"]


def test_multiple_choices_skip_footnotes_in_unchosen_choice(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("P:")
    _append(
        paragraph._p,
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w15"><w:r><w:t>C1</w:t></w:r></mc:Choice>'
        '<mc:Choice Requires="w14"><w:r><w:t>C2</w:t><w:footnoteReference w:id="1"/></w:r></mc:Choice>'
        '<mc:Fallback><w:r><w:t>FB</w:t><w:footnoteReference w:id="2"/></w:r></mc:Fallback>'
        "</mc:AlternateContent>",
    )
    _append(paragraph._p, '<w:r><w:t> After</w:t><w:footnoteReference w:id="3"/></w:r>')

    lines, _ = _read_all(
        document,
        tmp_path,
        footnotes={1: "Unchosen C2 note", 2: "Unchosen FB note", 3: "Real later note"},
    )
    assert lines == ["P:C1 After[^1]", "[^1]: Real later note"]


def test_fallback_only_alternate_content_keeps_footnotes(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("P:")
    _append(
        paragraph._p,
        "<mc:AlternateContent>"
        '<mc:Fallback><w:r><w:t>FB</w:t><w:footnoteReference w:id="1"/></w:r></mc:Fallback>'
        "</mc:AlternateContent>",
    )

    lines, _ = _read_all(document, tmp_path, footnotes={1: "Fallback note"})
    assert lines == ["P:FB[^1]", "[^1]: Fallback note"]


def test_multiple_choices_skip_text_box_in_unchosen_choice(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("P:")
    _append(
        paragraph._p,
        "<mc:AlternateContent>"
        '<mc:Choice Requires="w15"><w:r><w:t>C1</w:t></w:r></mc:Choice>'
        '<mc:Choice Requires="w14"><w:r><w:pict><v:shape><v:textbox>'
        "<w:txbxContent><w:p><w:r><w:t>C2Box</w:t></w:r></w:p></w:txbxContent>"
        "</v:textbox></v:shape></w:pict></w:r></mc:Choice>"
        "</mc:AlternateContent>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["P:C1"]


def test_fallback_only_alternate_content_keeps_text_box(tmp_path):
    document = Document()
    paragraph = document.add_paragraph("Anchor")
    _append(
        paragraph._p,
        "<w:r><mc:AlternateContent>"
        "<mc:Fallback><w:pict><v:shape><v:textbox>"
        "<w:txbxContent><w:p><w:r><w:t>FallbackBox</w:t></w:r></w:p></w:txbxContent>"
        "</v:textbox></v:shape></w:pict></mc:Fallback>"
        "</mc:AlternateContent></w:r>",
    )

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Anchor", "FallbackBox"]



@pytest.mark.parametrize("inside_run", [True, False])
def test_emoji_saved_as_symbol_reads_fallback_character(tmp_path, inside_run):
    symbol = (
        '<w16se:symEx xmlns:w16se="http://schemas.microsoft.com/office/word/2015/wordml/symex" '
        'w16se:font="Segoe UI Emoji" w16se:char="1F60A"/>'
    )
    choice, fallback = symbol, "<w:t>\U0001F60A</w:t>"
    if not inside_run:
        choice, fallback = f"<w:r>{choice}</w:r>", f"<w:r>{fallback}</w:r>"
    xml = (
        "<mc:AlternateContent>"
        f'<mc:Choice Requires="w16se">{choice}</mc:Choice>'
        f"<mc:Fallback>{fallback}</mc:Fallback>"
        "</mc:AlternateContent>"
    )
    document = Document()
    paragraph = document.add_paragraph("Hi ")
    _append(paragraph._p, f"<w:r>{xml}</w:r>" if inside_run else xml)

    lines, _ = _read_all(document, tmp_path)
    assert lines == ["Hi \U0001F60A"]
