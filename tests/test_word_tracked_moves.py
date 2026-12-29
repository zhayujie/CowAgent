"""Text moved with Track Changes on is read once, at its new place."""

import pytest

from agent.tools.read.read import Read
from common.office_text import docx_text_plain, iter_docx_body_text


def _wrap_run(run, tag, revision):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    move = OxmlElement(tag)
    move.set(qn("w:id"), revision)
    move.set(qn("w:author"), "Reviewer")
    move.set(qn("w:date"), "2026-12-22T00:00:00Z")
    run._r.addprevious(move)
    move.append(run._r)


@pytest.mark.parametrize("placement", ["paragraph", "inline"])
def test_tracked_move_is_read_at_its_new_place(tmp_path, placement):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    before = document.add_paragraph("" if placement == "paragraph" else "Terms: ")
    _wrap_run(before.add_run("Payment within 30 days."), "w:moveFrom", "1")
    document.add_paragraph("Delivery in March.")
    after = document.add_paragraph("" if placement == "paragraph" else "Finally: ")
    _wrap_run(after.add_run("Payment within 30 days."), "w:moveTo", "2")
    path = tmp_path / "contract.docx"
    document.save(path)

    old, new = ("", "") if placement == "paragraph" else ("Terms: ", "Finally: ")
    expected = [old, "Delivery in March.", new + "Payment within 30 days."]
    assert list(iter_docx_body_text(docx.Document(path))) == expected
    assert docx_text_plain(path) == "\n".join(expected)

    result = Read({"cwd": str(tmp_path)}).execute({"path": str(path)})
    assert result.status == "success", result.result
    assert result.result["content"].count("Payment within 30 days.") == 1
