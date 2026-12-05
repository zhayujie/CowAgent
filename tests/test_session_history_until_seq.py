# encoding:utf-8
"""A malformed `until_seq` cursor must mean "no cursor", not blow up.

The handler guarded the cast with `until_seq.lstrip("-").isdigit()`. `lstrip`
removes *every* leading dash, so `--5` passed that check and then `int("--5")`
raised ValueError inside the handler — the chat view got
`invalid literal for int() with base 10: '--5'` instead of the first page. The
same guard also let a bare `-` through as "no cursor" by accident, which is
fine, but the multi-dash case was not.

Paging a live reply uses this cursor (`?until_seq=`), so it is reachable from a
bookmark or a hand-edited URL, not only from a broken client.
"""
import json
import sys
import os

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from channel.web.api import sessions as api


class _Params(dict):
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
def store(monkeypatch):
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


@pytest.mark.parametrize("cursor", ["--5", "---7", "5-5", "abc", "-"])
def test_a_malformed_cursor_is_treated_as_absent(store, monkeypatch, cursor):
    result = _get(monkeypatch, until_seq=cursor)
    assert result["status"] == "success"
    assert store.calls[0]["until_seq"] is None


@pytest.mark.parametrize("cursor,expected", [("12", 12), ("-3", -3), (" 42 ", 42)])
def test_a_real_cursor_still_parses(store, monkeypatch, cursor, expected):
    result = _get(monkeypatch, until_seq=cursor)
    assert result["status"] == "success"
    assert store.calls[0]["until_seq"] == expected
