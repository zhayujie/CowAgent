"""What someone typed, picked or ticked in a fillable PDF is read along with the page's own text."""

import pytest

pytest.importorskip("pypdf")

from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject, TextStringObject,
)

from agent.tools.read.read import Read
from agent.tools.web_fetch.web_fetch import WebFetch

_HIDDEN = 2
_NO_VIEW = 32
_MULTI_SELECT = 1 << 21
_PASSWORD = 1 << 13
_RADIO = 1 << 15
_PUSH_BUTTON = 1 << 16


def _pdf_object(value):
    if isinstance(value, dict):
        return DictionaryObject({NameObject(key): _pdf_object(item) for key, item in value.items()})
    if isinstance(value, list):
        return ArrayObject(_pdf_object(item) for item in value)
    if isinstance(value, int):
        return NumberObject(value)
    if isinstance(value, str):
        return NameObject(value) if value.startswith("/") else TextStringObject(value)
    return value


def _add_page(writer, text=""):
    page = writer.add_blank_page(300, 300)
    if text:
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 20 250 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(content)
        page[NameObject("/Resources")] = _pdf_object(
            {"/Font": {"/F1": {"/Type": "/Font", "/Subtype": "/Type1", "/BaseFont": "/Helvetica"}}})
    page[NameObject("/Annots")] = ArrayObject()
    return page


def _add_widget(writer, page, **entries):
    widget = _pdf_object({"/Subtype": "/Widget", **{f"/{key}": value for key, value in entries.items()}})
    widget[NameObject("/Rect")] = ArrayObject(FloatObject(n) for n in (20, 20, 200, 40))
    reference = writer._add_object(widget)
    page["/Annots"].append(reference)
    return reference


@pytest.fixture
def read_form(tmp_path):
    """Read a one-page form with the given fields through both tools, which must agree."""
    def _read(*fields, text="Application"):
        writer = PdfWriter()
        page = _add_page(writer, text)
        for field in fields:
            _add_widget(writer, page, **field)
        return _read_both(writer, tmp_path)
    return _read


def _read_both(writer, tmp_path):
    path = tmp_path / "form.pdf"
    writer.write(path)
    result = Read({"cwd": str(tmp_path)}).execute({"path": str(path)})
    assert result.status == "success", result.result
    # Drop the line numbers of the read tool.
    lines = [line.partition("|")[2] for line in result.result["content"].split("\n")]
    fetched = WebFetch()._parse_document(str(path), ".pdf").split("\n")
    pages = result.result["total_pages"]
    assert [line.replace(f"/{pages} ---", " ---") for line in fetched] == lines
    return lines


def test_typed_text_follows_the_page_text(read_form):
    assert read_form(
        {"FT": "/Tx", "T": "name", "TU": "Full name", "V": "Ada Lovelace"},
        {"FT": "/Tx", "T": "city", "V": "بغداد"},
    ) == ["--- Page 1 ---", "Application", "", "[Form fields]", "Full name: Ada Lovelace", "city: بغداد"]


def test_page_with_nothing_but_fields_is_not_empty(read_form):
    assert read_form({"FT": "/Tx", "T": "name", "V": "Ada"}, text="") == [
        "--- Page 1 ---", "[Form fields]", "name: Ada"]


def test_unfilled_form_reads_as_before(read_form):
    assert read_form(
        {"FT": "/Tx", "T": "name"},
        {"FT": "/Tx", "T": "city", "V": ""},
        {"FT": "/Btn", "T": "agree", "V": "/Off", "AS": "/Off"},
        {"FT": "/Btn", "T": "send", "Ff": _PUSH_BUTTON, "V": "Send"},
        {"FT": "/Sig", "T": "signature", "V": {"/Type": "/Sig"}},
    ) == ["--- Page 1 ---", "Application"]


def test_ticked_boxes_and_radio_buttons(read_form):
    assert read_form(
        {"FT": "/Btn", "T": "agree", "V": "/Yes", "AS": "/Yes"},
        {"FT": "/Btn", "T": "news", "V": "/Yes"},
        {"FT": "/Btn", "T": "size", "Ff": _RADIO, "V": "/Large", "AS": "/Large"},
        {"FT": "/Btn", "T": "colour", "Ff": _RADIO, "V": "/1", "AS": "/1", "Opt": ["Red", "Green"]},
    )[3:] == ["[Form fields]", "agree: checked (Yes)", "news: checked (Yes)", "size: Large", "colour: Green"]


def test_lists_give_the_text_shown_on_screen(read_form):
    options = [["iq", "Iraq"], ["jp", "Japan"], ["pe", "Peru"]]
    assert read_form(
        {"FT": "/Ch", "T": "country", "V": "jp", "Opt": options},
        {"FT": "/Ch", "T": "visited", "Ff": _MULTI_SELECT, "V": ["iq", "pe"], "Opt": options},
        {"FT": "/Ch", "T": "fruit", "V": "Fig", "Opt": ["Apple", "Fig"]},
    )[4:] == ["country: Japan", "visited: Iraq, Peru", "fruit: Fig"]


def test_hidden_and_password_fields_are_left_out(read_form):
    assert read_form(
        {"FT": "/Tx", "T": "token", "V": "secret", "F": _HIDDEN},
        {"FT": "/Tx", "T": "print", "V": "secret", "F": _NO_VIEW},
        {"FT": "/Tx", "T": "pin", "V": "secret", "Ff": _PASSWORD},
        {"FT": "/Tx", "T": "name", "V": "Ada", "F": 4},
    )[3:] == ["[Form fields]", "name: Ada"]


def test_field_settings_come_from_its_parents(tmp_path):
    writer = PdfWriter()
    page = _add_page(writer)
    group = writer._add_object(_pdf_object({"/T": "applicant", "/TU": "About you", "/FT": "/Tx"}))
    name = writer._add_object(_pdf_object({"/T": "name", "/V": "Ada", "/Parent": group}))
    # The same field shown twice, and another one that happens to hold the same answer.
    _add_widget(writer, page, Parent=name)
    _add_widget(writer, page, Parent=name)
    _add_widget(writer, page, Parent=group, T="nickname", V="Ada")
    assert _read_both(writer, tmp_path)[2:] == ["applicant.name: Ada", "applicant.nickname: Ada"]


def test_equal_answers_of_fields_with_the_same_description_are_kept(read_form):
    assert read_form(
        {"FT": "/Tx", "T": "row1", "TU": "Quantity", "V": "1"},
        {"FT": "/Tx", "T": "row2", "TU": "Quantity", "V": "1"},
    )[4:] == ["Quantity: 1", "Quantity: 1"]


def test_long_text_with_line_breaks(tmp_path):
    writer = PdfWriter()
    stream = DecodedStreamObject()
    stream.set_data(b"first\rsecond")
    _add_widget(writer, _add_page(writer), FT="/Tx", T="notes", V=writer._add_object(stream))
    assert _read_both(writer, tmp_path)[2:] == ["notes: first", "second"]


def test_fields_stay_on_their_own_page(tmp_path):
    writer = PdfWriter()
    for number in ("one", "two"):
        _add_widget(writer, _add_page(writer, f"Page {number}"), FT="/Tx", T="answer", V=number)
    assert _read_both(writer, tmp_path) == [
        "--- Page 1 ---", "Page one", "", "[Form fields]", "answer: one", "",
        "--- Page 2 ---", "Page two", "", "[Form fields]", "answer: two"]


def test_broken_form_keeps_the_page_text(tmp_path):
    writer = PdfWriter()
    page = _add_page(writer, "Application")
    looped = _add_widget(writer, page, FT="/Tx", T="name", V="Ada")
    looped.get_object()[NameObject("/Parent")] = looped
    page["/Annots"].append(NumberObject(7))
    assert _read_both(writer, tmp_path)[:2] == ["--- Page 1 ---", "Application"]

    page[NameObject("/Annots")] = NumberObject(7)
    assert _read_both(writer, tmp_path) == ["--- Page 1 ---", "Application"]
