"""Word, Excel and PowerPoint 97-2003 files (.doc/.xls/.ppt) in the read and web_fetch tools.

Both tools list these suffixes as Office files, but they are OLE2 compound
files, not zip packages: python-docx / python-pptx answered "Package not found
at '<path>'" for a file that exists, and openpyxl refused .xls. The tools now
recognise them by their signature and say what the file is and how to convert it.
"""
import pytest
import requests

from agent.tools.read.read import Read
from agent.tools.web_fetch import web_fetch
from common.office_text import is_legacy_office

# The OLE2 compound-file signature every 97-2003 Office file starts with.
OLE_HEADER = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00\x01\x02\x03" * 16

LEGACY = [(".doc", "Word", ".docx"), (".xls", "Excel", ".xlsx"), (".ppt", "PowerPoint", ".pptx")]


def _read(tmp_path, name, payload=OLE_HEADER):
    path = tmp_path / name
    path.write_bytes(payload)
    return Read({"cwd": str(tmp_path)}).execute({"path": str(path)})


@pytest.mark.parametrize("suffix, app, modern", LEGACY)
def test_read_says_what_a_legacy_file_is_and_how_to_convert_it(tmp_path, suffix, app, modern):
    result = _read(tmp_path, f"report{suffix}")

    assert result.status == "error"
    assert result.result == (
        f"This is a {app} 97-2003 file ({suffix}), which cannot be read directly. "
        f"Save it as {modern} (for example with File > Save As in {app}) and read that file instead."
    )
    assert "Package not found" not in result.result


@pytest.mark.parametrize("suffix", [".doc", ".xls", ".ppt"])
def test_detection_goes_by_the_signature_and_the_suffix(tmp_path, suffix):
    legacy = tmp_path / f"legacy{suffix}"
    legacy.write_bytes(OLE_HEADER)
    zipped = tmp_path / f"zipped{suffix}"
    zipped.write_bytes(b"PK\x03\x04" + b"\x00" * 60)
    renamed = tmp_path / "legacy.bin"
    renamed.write_bytes(OLE_HEADER)

    assert is_legacy_office(str(legacy), suffix)
    assert not is_legacy_office(str(zipped), suffix)
    assert not is_legacy_office(str(renamed), ".docx")
    assert not is_legacy_office(str(tmp_path / f"missing{suffix}"), suffix)


def test_a_docx_named_doc_is_still_read_as_docx(tmp_path):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("Saved as .doc by mistake")
    path = tmp_path / "report.doc"
    document.save(path)

    result = Read({"cwd": str(tmp_path)}).execute({"path": str(path)})

    assert result.status == "success", result.result
    assert "Saved as .doc by mistake" in result.result["content"]


def _fetch(tmp_path, monkeypatch, content_type, url):
    response = requests.Response()
    response.status_code = 200
    response.headers["Content-Type"] = content_type
    response.url = url
    response._content = OLE_HEADER
    response._content_consumed = True
    tool = web_fetch.WebFetch({"cwd": str(tmp_path)})
    monkeypatch.setattr(tool, "_safe_get", lambda target, **kwargs: response)
    monkeypatch.setattr(web_fetch, "read_response", lambda response, limit, max_seconds=0: OLE_HEADER)
    return tool.execute({"url": url})


@pytest.mark.parametrize("content_type, url, app, modern", [
    ("application/vnd.ms-excel", "https://example.test/report.xls", "Excel", ".xlsx"),
    ("application/vnd.ms-powerpoint", "https://example.test/report.ppt", "PowerPoint", ".pptx"),
])
def test_web_fetch_says_what_a_legacy_download_is(tmp_path, monkeypatch, content_type, url, app, modern):
    result = _fetch(tmp_path, monkeypatch, content_type, url)

    assert result.status == "error"
    assert f"This is a {app} 97-2003 file" in result.result
    assert f"Save it as {modern}" in result.result
    assert "xlrd" not in result.result and "Package not found" not in result.result
