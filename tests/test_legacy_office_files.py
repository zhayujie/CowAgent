"""Word, Excel and PowerPoint 97-2003 files (.doc/.xls/.ppt) in the read and web_fetch tools.

Both tools list these suffixes as Office files, but they are OLE2 compound
files, not zip packages: python-docx / python-pptx answered "Package not found
at '<path>'" for a file that exists, and openpyxl refused .xls. They are now
read with the optional opendockit package, and without it the tool says what
the file is and what to install, instead of an error about a missing file.
"""
import sys
import types

import pytest
import requests

from agent.tools.read.read import Read
from agent.tools.web_fetch import web_fetch

# The OLE2 compound-file signature every 97-2003 Office file starts with.
OLE_HEADER = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00\x01\x02\x03" * 16

LEGACY = [".doc", ".xls", ".ppt"]


@pytest.fixture
def without_opendockit(monkeypatch):
    monkeypatch.setitem(sys.modules, "opendockit", None)  # import raises ImportError


@pytest.fixture
def converted(monkeypatch):
    """A stand-in opendockit that records which files it converted."""
    seen = []

    def convert_file(path, options):
        assert options.max_chars is None  # the tool pages the text itself; nothing is cut off
        assert options.extract_images is False
        seen.append(str(path))
        return types.SimpleNamespace(text="## Slide 1: Quarterly revenue\n\n| Region | Total |\n| --- | --- |\n| East | 42 |")

    monkeypatch.setitem(sys.modules, "opendockit", types.SimpleNamespace(
        convert_file=convert_file, ConvertOptions=lambda **options: types.SimpleNamespace(**options)))
    return seen


def _read(tmp_path, name, payload=OLE_HEADER):
    path = tmp_path / name
    path.write_bytes(payload)
    return Read({"cwd": str(tmp_path)}).execute({"path": str(path)})


@pytest.mark.parametrize("suffix", LEGACY)
def test_read_says_what_a_legacy_file_needs(tmp_path, without_opendockit, suffix):
    result = _read(tmp_path, f"report{suffix}")

    assert result.status == "error"
    assert "97-2003" in result.result and "pip install opendockit" in result.result
    assert "Package not found" not in result.result
    assert "xlrd" not in result.result


@pytest.mark.parametrize("suffix", LEGACY)
def test_read_converts_a_legacy_file_with_opendockit(tmp_path, converted, suffix):
    result = _read(tmp_path, f"report{suffix}")

    assert result.status == "success", result.result
    assert "| East | 42 |" in result.result["content"]
    assert converted == [str(tmp_path / f"report{suffix}")]


def test_a_docx_named_doc_is_still_read_as_docx(tmp_path, converted):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("Saved as .doc by mistake")
    path = tmp_path / "report.doc"
    document.save(path)

    result = Read({"cwd": str(tmp_path)}).execute({"path": str(path)})

    assert result.status == "success", result.result
    assert "Saved as .doc by mistake" in result.result["content"]
    assert converted == []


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


CONTENT_TYPES = [("application/vnd.ms-excel", "https://example.test/report.xls"),
                 ("application/vnd.ms-powerpoint", "https://example.test/report.ppt")]


@pytest.mark.parametrize("content_type, url", CONTENT_TYPES)
def test_web_fetch_converts_a_legacy_download_with_opendockit(tmp_path, monkeypatch, converted, content_type, url):
    result = _fetch(tmp_path, monkeypatch, content_type, url)

    assert result.status == "success", result.result
    assert "| East | 42 |" in result.result
    assert len(converted) == 1


@pytest.mark.parametrize("content_type, url", CONTENT_TYPES)
def test_web_fetch_says_what_a_legacy_download_needs(tmp_path, monkeypatch, without_opendockit, content_type, url):
    result = _fetch(tmp_path, monkeypatch, content_type, url)

    assert result.status == "error"
    assert "pip install opendockit" in result.result
    assert "xlrd" not in result.result and "Package not found" not in result.result
