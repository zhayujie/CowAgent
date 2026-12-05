# encoding:utf-8
"""The artifact endpoints answer a bad number with their own message.

The list takes `offset` / `limit` from the query string and the three actions
take `id` from a JSON body, all of them built by the caller. They used to reach
`int()` directly, so a cleared field or a hand-written request put Python's own
wording (`invalid literal for int() with base 10: 'abc'`) in front of the user.
"""
import json

import pytest

from channel.web.api import artifacts as api


class _Params(dict):
    __getattr__ = dict.get


class _Profile:
    workspace = "/tmp/ws"


class _Registry:
    default_agent_id = "default"

    def list(self, include_disabled=False):
        return []

    def get(self, *args, **kwargs):
        return _Profile()


class _Store:
    def __init__(self):
        self.calls = []

    def list_artifacts(self, **kwargs):
        self.calls.append(("list", kwargs))
        return {"items": [], "has_more": False}

    def set_artifact_pinned(self, artifact_id, pinned):
        self.calls.append(("pin", artifact_id))
        return 123

    def set_artifact_title(self, artifact_id, title):
        self.calls.append(("rename", artifact_id))
        return True

    def delete_artifact(self, artifact_id):
        self.calls.append(("delete", artifact_id))
        return 1


@pytest.fixture
def store(monkeypatch):
    store = _Store()
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api.web, "header", lambda *a, **kw: None)
    monkeypatch.setattr("agent.memory.get_conversation_store", lambda *a, **kw: store)
    monkeypatch.setattr("agent.registry.get_agent_registry", lambda: _Registry())
    return store


def _get(monkeypatch, **params):
    defaults = {"scope": "all", "kind": "", "q": "", "path": "", "offset": "0", "limit": "60"}
    defaults.update(params)
    monkeypatch.setattr(api.web, "input", lambda **kw: _Params(defaults))
    return json.loads(api.ArtifactsHandler().GET())


def _post(monkeypatch, handler, body):
    monkeypatch.setattr(api.web, "data", lambda: json.dumps(body).encode())
    return json.loads(handler().POST())


def test_a_junk_window_falls_back_to_the_first_page(store, monkeypatch):
    result = _get(monkeypatch, offset="abc", limit="xyz")
    assert result["status"] == "success"
    _, kwargs = store.calls[0]
    assert (kwargs["offset"], kwargs["limit"]) == (0, 60)


def test_a_valid_window_is_unchanged(store, monkeypatch):
    result = _get(monkeypatch, offset="40", limit="10")
    assert result["status"] == "success"
    _, kwargs = store.calls[0]
    assert (kwargs["offset"], kwargs["limit"]) == (40, 10)


@pytest.mark.parametrize("handler", [api.ArtifactPinHandler, api.ArtifactRenameHandler, api.ArtifactDeleteHandler])
def test_a_non_numeric_id_is_reported_not_raised(store, monkeypatch, handler):
    result = _post(monkeypatch, handler, {"id": "abc", "pinned": True, "title": "x"})
    assert result["status"] == "error"
    assert result["message"] == "id must be an integer"
    assert store.calls == []


@pytest.mark.parametrize("handler", [api.ArtifactPinHandler, api.ArtifactRenameHandler, api.ArtifactDeleteHandler])
def test_a_missing_id_is_reported_not_raised(store, monkeypatch, handler):
    result = _post(monkeypatch, handler, {"pinned": True, "title": "x"})
    assert result["status"] == "error"
    assert result["message"] == "id must be an integer"
    assert store.calls == []


def test_a_valid_id_still_reaches_the_store(store, monkeypatch):
    result = _post(monkeypatch, api.ArtifactPinHandler, {"id": 7, "pinned": True})
    assert result["status"] == "success"
    assert store.calls == [("pin", 7)]
