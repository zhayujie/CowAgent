"""The Skill Hub listing the console's add dialog browses and installs from.

It pages the catalog, searches it, marks what is already installed and gives
names in the console's language; a hub it cannot reach is an error, not an
empty list.
"""
import json

import pytest

import cli.utils
from channel.web.api import skills as skills_api
from common import i18n

_HUB = [
    {"name": "pdf", "display_name": "PDF处理", "display_name_en": "PDF Processing",
     "description": "处理PDF文件", "description_en": "Work with PDF files", "version": "1.0.0"},
    {"name": "docx", "display_name": "文档处理", "description": "处理Word文件"},
    {"display_name": "no name"},
]


class _Resp:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


@pytest.fixture
def hub(monkeypatch):
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append((url, params))
        return _Resp({"skills": _HUB, "total": 45})

    monkeypatch.setattr(cli.utils, "skill_hub", lambda: ("https://hub.example.com/api", {}))
    monkeypatch.setattr("requests.get", fake_get)
    lang = i18n.get_language()
    yield calls
    i18n.set_language(lang)


def test_pages_the_catalog_and_marks_installed(hub):
    i18n.set_language(i18n.ZH)
    data = json.loads(skills_api._hub_list("", 2, {"docx"}))

    assert hub == [("https://hub.example.com/api/skills", {"page": 2, "limit": skills_api._HUB_PAGE_SIZE})]
    assert data["status"] == "success"
    assert [s["name"] for s in data["skills"]] == ["pdf", "docx"]
    assert data["skills"][0]["display_name"] == "PDF处理"
    assert [s["installed"] for s in data["skills"]] == [False, True]
    assert data["page"] == 2 and data["has_more"] is True


def test_search_uses_the_search_endpoint_without_paging(hub):
    i18n.set_language(i18n.ZH)
    data = json.loads(skills_api._hub_list(" pdf ", 3, set()))

    assert hub == [("https://hub.example.com/api/skills/search", {"q": "pdf"})]
    assert data["has_more"] is False


def test_english_console_prefers_english_fields(hub):
    i18n.set_language(i18n.EN)
    pdf, docx = json.loads(skills_api._hub_list("", 1, set()))["skills"]

    assert (pdf["display_name"], pdf["description"]) == ("PDF Processing", "Work with PDF files")
    # Without an English field the original text is kept.
    assert docx["display_name"] == "文档处理"


def test_console_language_wins_over_the_server_language(hub):
    # The console picks its language per browser; the server may run in another.
    i18n.set_language(i18n.ZH)
    pdf = json.loads(skills_api._hub_list("", 1, set(), "en"))["skills"][0]
    assert pdf["display_name"] == "PDF Processing"

    i18n.set_language(i18n.EN)
    pdf = json.loads(skills_api._hub_list("", 1, set(), "zh-Hant"))["skills"][0]
    assert pdf["display_name"] == i18n.to_traditional("PDF处理")

    # An unknown value falls back to the server language.
    pdf = json.loads(skills_api._hub_list("", 1, set(), "fr"))["skills"][0]
    assert pdf["display_name"] == "PDF Processing"


def test_unreachable_hub_is_an_error(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(cli.utils, "skill_hub", lambda: ("https://hub.example.com/api", {}))
    monkeypatch.setattr("requests.get", boom)
    data = json.loads(skills_api._hub_list("", 1, set()))

    assert data["status"] == "error"
