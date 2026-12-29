"""Offline contract tests for Context.dev freshness through the real web_search dispatch."""
import os
from unittest.mock import MagicMock, patch

import pytest

from agent.tools.web_search import providers
from agent.tools.web_search import web_search as search

KEY = "fixture-secret-not-a-real-key"
URL = "https://api.context.dev/v1/web/search"
BODY = {
    "query": "cow", "numResults": 3,
    "highlightsOptions": {"enabled": True, "maxCharacters": 1000},
    "timeoutOpts": {"milliseconds": 25000, "behavior": "fail"},
}


@pytest.fixture
def context_only(monkeypatch):
    monkeypatch.setattr(search, "conf", lambda: {"tools": {"web_search": {}}})
    monkeypatch.setattr(search, "configured_providers", lambda: ["context"])
    with patch.dict(os.environ, {"CONTEXT_DEV_API_KEY": KEY}):
        yield


@pytest.fixture
def post(monkeypatch):
    sent = []

    def fake_post(url, **kwargs):
        sent.append((url, kwargs))
        resp = MagicMock()
        resp.status_code = 200
        resp.json = lambda: {"results": [], "partial": False}
        return resp

    monkeypatch.setattr(search.requests, "post", fake_post)
    return sent


def run(**args):
    return search.WebSearch().execute({"query": "cow", "count": 3, **args})


def test_context_backend_accepts_freshness():
    assert providers.get_provider("context").accepts_freshness


@pytest.mark.parametrize("freshness,window", [
    ("oneDay", "last_24_hours"),
    ("oneWeek", "last_week"),
    ("oneMonth", "last_month"),
    ("oneYear", "last_year"),
])
def test_relative_window_is_sent_in_one_request(context_only, post, freshness, window):
    assert run(freshness=freshness).status == "success"
    assert len(post) == 1
    url, kwargs = post[0]
    assert url == URL
    assert kwargs["json"] == {**BODY, "freshness": window}
    assert kwargs["headers"]["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("args", [
    {},
    {"freshness": "noLimit"},
    {"freshness": "2025-01-01..2025-02-01"},
    {"freshness": "lastCentury"},
    {"freshness": ""},
    {"freshness": None},
    {"freshness": 7},
    {"freshness": ["oneDay"]},
    {"freshness": {"window": "oneDay"}},
])
def test_other_inputs_send_the_unchanged_body(context_only, post, args):
    assert run(**args).status == "success"
    assert len(post) == 1
    url, kwargs = post[0]
    assert url == URL
    assert kwargs["json"] == BODY


def test_partial_response_is_still_rejected(context_only, monkeypatch):
    resp = MagicMock()
    resp.status_code = 200
    resp.json = lambda: {"results": [], "partial": True}
    monkeypatch.setattr(search.requests, "post", lambda url, **kwargs: resp)
    assert run(freshness="oneWeek").status != "success"


def test_key_is_not_echoed_on_transport_error(context_only, monkeypatch):
    def boom(url, **kwargs):
        raise RuntimeError(f"upstream echoed {KEY}")

    monkeypatch.setattr(search.requests, "post", boom)
    result = run(freshness="oneWeek")
    assert result.status != "success"
    assert KEY not in repr(vars(result))
