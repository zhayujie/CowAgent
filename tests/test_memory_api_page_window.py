"""The memory view must page, not fail, on a malformed page parameter.

`MemoryService.list_files` documents that ``page`` and ``page_size`` are
clamped by ``page_window``, and ``/api/sessions`` calls that helper directly.
The handler cast them to ``int`` first, so ``?page=`` -- an empty value, a
stale bookmark, a client that clears the field -- raised inside the handler and
the viewer rendered ``invalid literal for int() with base 10: ''``.
"""

import json

import pytest

from channel.web.api import memory as api


class _Params(dict):
    """`web.input()`'s storage object: attribute and key access over one dict."""

    __getattr__ = dict.get


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "memory").mkdir()
    for day in ("01", "02", "03"):
        (tmp_path / "memory" / f"2026-10-{day}.md").write_text("note", encoding="utf-8")
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api, "_request_agent_id", lambda params: "")
    monkeypatch.setattr(api, "_get_workspace_root", lambda **kw: str(tmp_path))
    monkeypatch.setattr(api.web, "header", lambda *a, **kw: None)
    return tmp_path


def _get(monkeypatch, **params):
    defaults = {"page": "1", "page_size": "20", "category": "memory", "agent_id": ""}
    defaults.update(params)
    monkeypatch.setattr(api.web, "input", lambda **kw: _Params(defaults))
    return json.loads(api.MemoryHandler().GET())


def _names(payload):
    return [f["filename"] for f in payload["list"]]


def test_missing_parameter_falls_back_to_the_first_page(workspace, monkeypatch):
    """Control: the empty query string keeps working."""
    result = _get(monkeypatch, page="", page_size="")
    assert result["status"] == "success"
    assert (result["page"], result["page_size"]) == (1, 20)
    assert len(result["list"]) == 3


def test_non_numeric_page_falls_back_instead_of_erroring(workspace, monkeypatch):
    result = _get(monkeypatch, page="abc", page_size="xyz")
    assert result["status"] == "success"
    assert (result["page"], result["page_size"]) == (1, 20)


def test_out_of_range_page_is_clamped(workspace, monkeypatch):
    result = _get(monkeypatch, page="-5", page_size="0")
    assert result["status"] == "success"
    assert (result["page"], result["page_size"]) == (1, 1)


def test_numeric_page_still_walks_the_window(workspace, monkeypatch):
    """Control: valid paging is unchanged."""
    result = _get(monkeypatch, page="2", page_size="1")
    assert result["status"] == "success"
    assert (result["page"], result["page_size"]) == (2, 1)
    assert _names(result) == ["2026-10-02.md"]
