# encoding:utf-8
"""The session history view must page, not fail, on a malformed window.

`page_window` exists for exactly this (see its docstring, and the memory view's
regression test): a stale bookmark or a cleared field sends `?page=` or
`?page_size=abc`, which used to raise inside the handler and make the chat view
render the Python message instead of the first page. The list endpoint in this
same module already clamps through it; the history endpoint cast first.
"""
import json

import pytest

from channel.web.api import sessions as api


class _Params(dict):
    """`web.input()`'s storage object: attribute and key access over one dict."""

    __getattr__ = dict.get


class _Store:
    def __init__(self):
        self.calls = []

    def load_history_page(self, **kwargs):
        self.calls.append(kwargs)
        return {"messages": [], "total": 0, "has_more": False}


class _Channel:
    def resumable_stream(self, *args, **kwargs):
        return None


@pytest.fixture
def env(monkeypatch):
    store = _Store()
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api, "_request_agent_id", lambda params: "")
    monkeypatch.setattr(api, "_get_workspace_root", lambda *a, **kw: "/tmp/ws")
    monkeypatch.setattr(api.web, "header", lambda *a, **kw: None)
    monkeypatch.setattr(api, "WebChannel", _Channel)
    monkeypatch.setattr("agent.memory.get_conversation_store", lambda *a, **kw: store)
    return store


def _get(monkeypatch, **params):
    defaults = {"session_id": "s1", "page": "1", "page_size": "20", "agent_id": "", "until_seq": ""}
    defaults.update(params)
    monkeypatch.setattr(api.web, "input", lambda **kw: _Params(defaults))
    return json.loads(api.HistoryHandler().GET())


def test_a_missing_page_falls_back_to_the_first_window(env, monkeypatch):
    result = _get(monkeypatch, page="", page_size="")
    assert result["status"] == "success"
    assert (env.calls[0]["page"], env.calls[0]["page_size"]) == (1, 20)


def test_a_non_numeric_page_falls_back_instead_of_erroring(env, monkeypatch):
    result = _get(monkeypatch, page="abc", page_size="xyz")
    assert result["status"] == "success"
    assert (env.calls[0]["page"], env.calls[0]["page_size"]) == (1, 20)


def test_out_of_range_values_are_clamped(env, monkeypatch):
    result = _get(monkeypatch, page="-5", page_size="0")
    assert result["status"] == "success"
    assert (env.calls[0]["page"], env.calls[0]["page_size"]) == (1, 1)


def test_a_numeric_window_still_walks(env, monkeypatch):
    """Control: valid paging is unchanged."""
    result = _get(monkeypatch, page="3", page_size="7")
    assert result["status"] == "success"
    assert (env.calls[0]["page"], env.calls[0]["page_size"]) == (3, 7)
