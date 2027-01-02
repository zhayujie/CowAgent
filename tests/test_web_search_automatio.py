"""Offline contract tests for the Automatio backend through the real web_search dispatch."""
import json
from unittest.mock import MagicMock

import pytest
import requests

from agent.tools.web_search import web_search as search

KEY = "fixture-secret-not-a-real-key"


@pytest.fixture
def automatio_only(monkeypatch):
    monkeypatch.setattr(search, "conf", lambda: {"tools": {"web_search": {"automatio_api_key": KEY}}})
    monkeypatch.setattr(search, "configured_providers", lambda: ["automatio"])


@pytest.fixture
def api(automatio_only, monkeypatch):
    """Stub the HTTP layer; `api.status` and `api.body` set the answer."""
    stub = MagicMock(status=200, body={"success": True, "data": {"results": []}}, sent=[])

    def fake_post(url, **kwargs):
        stub.sent.append((url, kwargs))
        resp = MagicMock(status_code=stub.status, text=json.dumps(stub.body))
        resp.json = lambda: stub.body
        return resp

    monkeypatch.setattr(search.requests, "post", fake_post)
    return stub


def run(**args):
    return search.WebSearch().execute({"query": "cow", "count": 3, **args})


@pytest.mark.parametrize("args", [{}, {"freshness": "oneDay"}, {"summary": True}])
def test_request_shape(api, args):
    assert run(**args).status == "success"
    assert len(api.sent) == 1
    url, kwargs = api.sent[0]
    assert url == "https://automatio.ai/api/v1/tools/web_search"
    assert kwargs["json"] == {"query": "cow"}
    assert kwargs["headers"]["Authorization"] == f"Bearer {KEY}"
    assert kwargs["allow_redirects"] is False


def test_results_are_mapped(api):
    api.body = {"success": True, "data": {"results": [
        {"title": "Page A", "url": "https://example.com/a", "description": "About A.", "date": "Jan 2, 2026"},
        {"title": None, "url": "https://example.org/b"},
    ]}}
    result = run().result
    assert result["backend"] == "automatio"
    assert result["total"] == result["count"] == 2
    assert result["results"] == [
        {"title": "Page A", "url": "https://example.com/a", "snippet": "About A.",
         "siteName": "example.com", "datePublished": "Jan 2, 2026"},
        {"title": "example.org", "url": "https://example.org/b", "snippet": "",
         "siteName": "example.org", "datePublished": ""},
    ]


def test_unusable_links_are_skipped_and_count_is_kept(api):
    bad = ["x", {}, {"url": None}, {"url": "javascript:alert(1)"}, {"url": "http://[broken"}]
    api.body = {"data": {"results": bad + [{"url": f"https://example.com/{i}"} for i in range(5)]}}
    urls = [r["url"] for r in run().result["results"]]
    assert urls == ["https://example.com/0", "https://example.com/1", "https://example.com/2"]


@pytest.mark.parametrize("body", [[], None, {}, {"data": None}, {"data": {"results": {"url": "x"}}}])
def test_malformed_answers_fail(api, body):
    api.body = body
    result = run()
    assert result.status == "error"
    assert "Invalid Automatio search results" in result.result


@pytest.mark.parametrize("status,expected", [
    (401, "Invalid Automatio API key"), (402, "credits exhausted"), (429, "rate limit"), (307, "HTTP 307"), (500, "HTTP 500"),
])
def test_http_errors_do_not_echo_the_body(api, status, expected):
    api.status, api.body = status, {"error": {"message": "private-body-text"}}
    result = run()
    assert result.status == "error"
    assert expected in result.result
    assert "private-body-text" not in result.result


@pytest.mark.parametrize("error,expected", [
    (requests.Timeout(KEY), "timed out"), (requests.ConnectionError(KEY), "Automatio search failed"),
])
def test_transport_errors_do_not_leak_the_key(automatio_only, monkeypatch, error, expected):
    monkeypatch.setattr(search.requests, "post", MagicMock(side_effect=error))
    result = run()
    assert result.status == "error"
    assert expected in result.result
    assert KEY not in result.result


def test_key_resolution(monkeypatch):
    monkeypatch.setenv("AUTOMATIO_API_KEY", "env-key")
    monkeypatch.setattr(search, "conf", lambda: {})
    assert search._get_api_key("automatio") == "env-key"
    monkeypatch.setattr(search, "conf", lambda: {"tools": {"web_search": {"automatio_api_key": KEY}}})
    assert search._get_api_key("automatio") == KEY
