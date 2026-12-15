"""Search backends share one interface; a backend's own params only reach the
schema while it is the one bound to search."""
import dataclasses
import inspect

import pytest

from agent.tools.web_search import providers
from agent.tools.web_search import web_search as ws

OBJECTIVE = {"objective": {"type": "string", "description": "What the search is for."}}


def test_every_backend_has_a_search_matching_its_declared_args():
    for backend in providers.PROVIDERS:
        method = getattr(ws.WebSearch, f"_search_{backend.name}")
        names = list(inspect.signature(method).parameters)[1:]
        expected = ["query", "count"]
        if backend.accepts_freshness:
            expected.append("freshness")
        if backend.accepts_summary:
            expected.append("summary")
        expected.extend(backend.params)
        assert names == expected, backend.name


def test_dispatch_goes_through_the_backend(monkeypatch):
    monkeypatch.setattr(ws, "configured_providers", lambda: ["tavily"])
    tool = ws.WebSearch()
    calls = []
    monkeypatch.setattr(tool, "_search_tavily", lambda q, c: calls.append((q, c)) or ws.ToolResult.success({}))
    tool.execute({"query": "cow", "count": 3})
    assert calls == [("cow", 3)]


@pytest.fixture
def keenable_with_params(monkeypatch):
    backend = dataclasses.replace(providers.get_provider("keenable"), params=OBJECTIVE)
    monkeypatch.setitem(providers._BY_NAME, "keenable", backend)


def _schema(monkeypatch, available, strategy="auto", pinned=""):
    monkeypatch.setattr(ws, "configured_providers", lambda: available)
    monkeypatch.setattr(ws, "_configured_strategy", lambda: strategy)
    monkeypatch.setattr(ws, "_configured_provider", lambda: pinned)
    return ws.WebSearch().get_json_schema()["parameters"]["properties"]


def test_params_appear_when_the_backend_is_the_only_one(monkeypatch, keenable_with_params):
    assert "objective" in _schema(monkeypatch, ["keenable"])


def test_params_appear_when_the_backend_is_pinned(monkeypatch, keenable_with_params):
    assert "objective" in _schema(monkeypatch, ["tavily", "keenable"], strategy="fixed", pinned="keenable")


def test_params_stay_out_while_calls_may_switch_backends(monkeypatch, keenable_with_params):
    props = _schema(monkeypatch, ["tavily", "keenable"])
    assert "objective" not in props
    assert props["provider"]["enum"] == ["tavily", "keenable"]


def test_params_stay_out_when_another_backend_is_bound(monkeypatch, keenable_with_params):
    assert "objective" not in _schema(monkeypatch, ["tavily"])
    assert "objective" not in _schema(monkeypatch, ["tavily", "keenable"], strategy="fixed", pinned="tavily")


def test_backend_reads_its_params_from_the_call(monkeypatch):
    seen = {}

    class _Keenable(providers.SearchProvider):
        def search(self, tool, query, count, freshness, summary, args):
            seen.update(args)
            return ws.ToolResult.success({})

    backend = _Keenable(**{f.name: getattr(providers.get_provider("keenable"), f.name)
                           for f in dataclasses.fields(providers.SearchProvider)})
    monkeypatch.setitem(providers._BY_NAME, "keenable", backend)
    monkeypatch.setattr(ws, "configured_providers", lambda: ["keenable"])
    ws.WebSearch().execute({"query": "cow", "objective": "compare prices"})
    assert seen["objective"] == "compare prices"
