"""Offline contract tests for the Seltz backend through the real web_search dispatch."""
import json
from unittest.mock import MagicMock

import pytest
import requests

from agent.tools.web_search import web_search as search

KEY = "fixture-secret-not-a-real-key"
URL = "https://api.seltz.ai/v1/search"
BODY = {
    "query": "cow", "max_results": 3,
    "fields": {
        "content": {"max_characters_per_result": 500},
        "snippets": {"max_snippets_per_result": 3, "max_tokens_per_result": 256, "max_tokens": 768},
        "properties": False,
    },
}


@pytest.fixture
def seltz_only(monkeypatch):
    monkeypatch.setattr(search, "conf", lambda: {"tools": {"web_search": {"seltz_api_key": KEY}}})
    monkeypatch.setattr(search, "configured_providers", lambda: ["seltz"])


@pytest.fixture
def api(seltz_only, monkeypatch):
    """Stub the HTTP layer; `api.status` and `api.body` set the answer."""
    stub = MagicMock(status=200, body={"documents": []}, sent=[])

    def fake_post(url, **kwargs):
        stub.sent.append((url, kwargs))
        resp = MagicMock(status_code=stub.status, text=json.dumps(stub.body))
        resp.json = lambda: stub.body
        return resp

    monkeypatch.setattr(search.requests, "post", fake_post)
    return stub


def run(**args):
    return search.WebSearch().execute({"query": "cow", "count": 3, **args})


def test_request_shape(api):
    assert run().status == "success"
    assert len(api.sent) == 1
    url, kwargs = api.sent[0]
    assert url == URL
    assert kwargs["json"] == BODY
    assert kwargs["headers"]["x-api-key"] == KEY
    assert kwargs["allow_redirects"] is False


@pytest.mark.parametrize("freshness,dates", [
    ("oneDay", {"from_date": "now-1d"}),
    ("oneWeek", {"from_date": "now-1w"}),
    ("oneMonth", {"from_date": "now-1M"}),
    ("oneYear", {"from_date": "now-1y"}),
    ("2026-01-01..2026-02-01", {"from_date": "2026-01-01", "to_date": "2026-02-01"}),
])
def test_freshness_becomes_a_date_window(api, freshness, dates):
    assert run(freshness=freshness).status == "success"
    assert api.sent[0][1]["json"] == {**BODY, **dates}


@pytest.mark.parametrize("freshness", [
    "noLimit", "", None, 7, ["oneDay"], "lastCentury", "2026-01-01", "2026-13-01..2026-14-01", "2026-02-01..2026-01-01",
])
def test_unsupported_freshness_sends_the_plain_body(api, freshness):
    assert run(freshness=freshness).status == "success"
    assert api.sent[0][1]["json"] == BODY


def test_results_are_mapped(api):
    api.body = {"documents": [
        {
            "url": "https://example.com/a", "published_date": "2026-01-02T00:00:00Z",
            "content": "# Page A\n\nIntro.", "snippets": [{"text": "First."}, {"text": None}, {"text": "Second."}],
        },
        {"url": "https://example.org/b", "content": "No heading here.", "snippets": [], "published_date": None},
        {"url": "https://example.net/c"},
    ]}
    result = run().result
    assert result["backend"] == "seltz"
    assert result["total"] == result["count"] == 3
    assert result["results"] == [
        {"title": "Page A", "url": "https://example.com/a", "snippet": "First.\nSecond.",
         "siteName": "example.com", "datePublished": "2026-01-02T00:00:00Z"},
        {"title": "example.org", "url": "https://example.org/b", "snippet": "No heading here.",
         "siteName": "example.org", "datePublished": ""},
        {"title": "example.net", "url": "https://example.net/c", "snippet": "",
         "siteName": "example.net", "datePublished": ""},
    ]


def test_unusable_links_are_skipped_and_count_is_kept(api):
    bad = ["x", {}, {"url": None}, {"url": "javascript:alert(1)"}, {"url": "http://[broken"}]
    api.body = {"documents": bad + [{"url": f"https://example.com/{i}"} for i in range(5)]}
    urls = [r["url"] for r in run().result["results"]]
    assert urls == ["https://example.com/0", "https://example.com/1", "https://example.com/2"]


@pytest.mark.parametrize("body", [[], None, {}, {"documents": None}, {"documents": {"url": "x"}}])
def test_malformed_answers_fail(api, body):
    api.body = body
    result = run()
    assert result.status == "error"
    assert "Invalid Seltz search results" in result.result


@pytest.mark.parametrize("status,expected", [
    (401, "Invalid Seltz API key"), (402, "credits exhausted"), (429, "rate limit"), (307, "HTTP 307"), (500, "HTTP 500"),
])
def test_http_errors_do_not_echo_the_body(api, status, expected):
    api.status, api.body = status, {"error": {"code": "X", "message": "private-body-text"}}
    result = run()
    assert result.status == "error"
    assert expected in result.result
    assert "private-body-text" not in result.result


@pytest.mark.parametrize("error,expected", [
    (requests.Timeout(KEY), "timed out"), (requests.ConnectionError(KEY), "Seltz search failed"),
])
def test_transport_errors_do_not_leak_the_key(seltz_only, monkeypatch, error, expected):
    monkeypatch.setattr(search.requests, "post", MagicMock(side_effect=error))
    result = run()
    assert result.status == "error"
    assert expected in result.result
    assert KEY not in result.result


def test_key_resolution(monkeypatch):
    monkeypatch.setenv("SELTZ_API_KEY", "env-key")
    monkeypatch.setattr(search, "conf", lambda: {})
    assert search._get_api_key("seltz") == "env-key"
    monkeypatch.setattr(search, "conf", lambda: {"tools": {"web_search": {"seltz_api_key": KEY}}})
    assert search._get_api_key("seltz") == KEY
