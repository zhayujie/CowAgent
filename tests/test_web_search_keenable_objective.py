"""Keenable's optional `objective`: visible and sent only for Keenable, and
every other backend's schema and call stay as they were."""
import json
import logging
from unittest.mock import MagicMock

import pytest

from agent.tools.web_search import providers
from agent.tools.web_search import web_search as ws


def _props(monkeypatch, available, strategy="auto", pinned=""):
    monkeypatch.setattr(ws, "configured_providers", lambda: available)
    monkeypatch.setattr(ws, "_configured_strategy", lambda: strategy)
    monkeypatch.setattr(ws, "_configured_provider", lambda: pinned)
    return ws.WebSearch().get_json_schema()["parameters"]


@pytest.fixture
def post(monkeypatch):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"results": []}
    mock = MagicMock(return_value=resp)
    monkeypatch.setattr(ws.requests, "post", mock)
    monkeypatch.setattr(ws, "_get_api_key", lambda name: "key")
    return mock


def _keenable_body(post, **args):
    ws.WebSearch()._search_keenable("cow", 5, "noLimit", False, **args)
    return post.call_args.kwargs["json"]


def test_only_keenable_declares_params():
    assert {p.name for p in providers.PROVIDERS if p.params} == {"keenable"}
    assert list(providers.get_provider("keenable").params) == ["objective"]


def test_schema_shows_objective_only_when_keenable_is_bound(monkeypatch):
    schema = _props(monkeypatch, ["keenable"])
    assert "objective" in schema["properties"]
    assert "objective" not in schema["required"]
    assert len(schema["properties"]["objective"]["description"]) > 0
    assert "objective" in _props(monkeypatch, ["tavily", "keenable"], "fixed", "keenable")["properties"]
    assert "objective" not in _props(monkeypatch, ["tavily", "keenable"])["properties"]
    for other in ("tavily", "bocha", "searxng"):
        assert "objective" not in _props(monkeypatch, [other])["properties"]
        assert "objective" not in _props(monkeypatch, ["keenable", other], "fixed", other)["properties"]


def test_other_backends_do_not_receive_objective(monkeypatch):
    monkeypatch.setattr(ws, "configured_providers", lambda: ["tavily"])
    tool = ws.WebSearch()
    calls = []
    monkeypatch.setattr(tool, "_search_tavily", lambda *a, **k: calls.append((a, k)) or ws.ToolResult.success({}))
    tool.execute({"query": "cow", "count": 3, "objective": "should be ignored"})
    assert calls == [(("cow", 3), {})]


def test_keenable_request_unchanged_without_objective(post):
    expected = _keenable_body(post)
    assert "objective" not in expected
    for blank in (None, "", "  \n ", 5):
        assert _keenable_body(post, objective=blank) == expected


def test_keenable_objective_is_trimmed_and_capped(post):
    assert _keenable_body(post, objective="  find the 2026 deadline \n")["objective"] == "find the 2026 deadline"
    long = _keenable_body(post, objective="é" * 1500)["objective"]
    assert len(long) == ws.KEENABLE_OBJECTIVE_MAX_CHARS


def test_dispatch_passes_objective_to_keenable(monkeypatch, post):
    monkeypatch.setattr(ws, "configured_providers", lambda: ["keenable"])
    ws.WebSearch().execute({"query": "cow", "objective": "compare prices in 2026"})
    assert post.call_args.kwargs["json"]["objective"] == "compare prices in 2026"


def test_objective_is_never_logged(monkeypatch, post, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(ws, "configured_providers", lambda: ["keenable"])
    ws.WebSearch().execute({"query": "cow", "objective": "SECRET-OBJECTIVE-TEXT"})
    assert "provider=keenable" in caplog.text  # logging is captured here
    assert "SECRET-OBJECTIVE-TEXT" not in caplog.text
