# encoding:utf-8
import json

import pytest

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
def env(monkeypatch):
    store = _Store()
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api, "_request_agent_id", lambda params: "")
    monkeypatch.setattr(api, "_get_workspace_root", lambda *a, **kw: "/tmp/ws")
    monkeypatch.setattr(api.web, "header", lambda *a, **kw: None)
    monkeypatch.setattr(api, "WebChannel", _Channel)
    monkeypatch.setattr("agent.memory.get_conversation_store", lambda *a, **kw: store)
    return store


@pytest.mark.parametrize("page, page_size, expected", [
    ("", "", (1, 20)),
    ("abc", "xyz", (1, 20)),
    ("-5", "0", (1, 1)),
    ("3", "7", (3, 7)),
])
def test_history_page_window_is_clamped(env, monkeypatch, page, page_size, expected):
    params = _Params(session_id="s1", page=page, page_size=page_size, agent_id="", until_seq="")
    monkeypatch.setattr(api.web, "input", lambda **kw: params)

    result = json.loads(api.HistoryHandler().GET())

    assert result["status"] == "success"
    assert (env.calls[0]["page"], env.calls[0]["page_size"]) == expected
