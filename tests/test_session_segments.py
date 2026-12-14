"""A session id that lives in two Agents' stores is one row with segments.

The sidebar dedupes across Agent stores to keep one row per conversation.  The
turns in the other store must still be reachable, so such a row carries a
``segments`` list (largest copy first) and the console renders expandable
sub-rows from it.  A single-copy session must stay byte-for-byte unchanged.
"""

import json
import os
import sys
import types
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if "web" not in sys.modules:
    web_stub = types.ModuleType("web")
    web_stub.HTTPError = type("HTTPError", (Exception,), {})
    web_stub.cookies = lambda: {}
    web_stub.header = lambda *args, **kwargs: None
    web_stub.data = lambda: b"{}"
    web_stub.input = lambda **kwargs: types.SimpleNamespace(**kwargs)
    web_stub.setcookie = lambda *args, **kwargs: None
    web_stub.seeother = lambda *args, **kwargs: Exception("seeother")
    web_stub.notfound = lambda *args, **kwargs: Exception("notfound")
    web_stub.badrequest = lambda *args, **kwargs: Exception("badrequest")
    web_stub.application = lambda *args, **kwargs: types.SimpleNamespace(
        wsgifunc=lambda: None
    )
    web_stub.httpserver = types.SimpleNamespace(
        LogMiddleware=type("LogMiddleware", (), {"log": lambda *a, **k: None}),
        StaticMiddleware=lambda app: app,
        WSGIServer=lambda *a, **k: types.SimpleNamespace(serve_forever=lambda: None),
    )
    sys.modules["web"] = web_stub


def _stores(tmp_path):
    from agent.memory.conversation_store import ConversationStore

    a = ConversationStore(tmp_path / "a.db")
    b = ConversationStore(tmp_path / "b.db")
    # The split id: two turns in Agent a, one turn in Agent b.
    a.append_messages(session_id="shared", channel_type="web", messages=[
        {"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"},
    ])
    b.append_messages(session_id="shared", channel_type="web", messages=[
        {"role": "user", "content": "q3"}, {"role": "assistant", "content": "a3"},
    ])
    # A normal single-Agent conversation.
    a.append_messages(session_id="solo", channel_type="web", messages=[
        {"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"},
    ])
    return {"A": a, "B": b}


def _list(stores, tmp_path):
    from channel.web.api import sessions as sessions_api

    profiles = [
        types.SimpleNamespace(id="a", name="Agent A", workspace="A"),
        types.SimpleNamespace(id="b", name="Agent B", workspace="B"),
    ]
    with patch("agent.memory.get_conversation_store", lambda ws: stores[ws]), \
         patch("agent.workspace.project_store.get_project_map", lambda *a, **k: {}), \
         patch("agent.workspace.project_store.get_order", lambda: []), \
         patch("agent.workspace.session_prefs.members_index", lambda: {}), \
         patch.object(
             sessions_api, "_agent_badge",
             lambda p: {"id": p.id, "name": p.name, "avatar": ""},
         ), \
         patch("agent.registry.get_agent_registry") as registry:
        registry.return_value.list.return_value = profiles
        return sessions_api._list_sessions_across_agents(1, 50)


def test_split_session_carries_segments_largest_first(tmp_path):
    stores = _stores(tmp_path)
    result = _list(stores, tmp_path)

    rows = {s["session_id"]: s for s in result["sessions"]}
    row = rows["shared"]

    assert row["msg_count"] == 4
    assert [s["agent"]["id"] for s in row["segments"]] == ["a", "b"]
    assert [s["msg_count"] for s in row["segments"]] == [4, 2]
    assert row["segments"][1]["agent"]["name"] == "Agent B"
    assert result["total"] == 2


def test_single_copy_session_has_no_segments_key(tmp_path):
    stores = _stores(tmp_path)
    result = _list(stores, tmp_path)

    rows = {s["session_id"]: s for s in result["sessions"]}
    assert "segments" not in rows["solo"]


def test_sessions_endpoint_exposes_segments(tmp_path):
    """The HTTP handler serialises the same field the console reads."""
    from channel.web.api import sessions as sessions_api

    stores = _stores(tmp_path)
    profiles = [
        types.SimpleNamespace(id="a", name="Agent A", workspace="A"),
        types.SimpleNamespace(id="b", name="Agent B", workspace="B"),
    ]
    params = types.SimpleNamespace(
        page="1", page_size="50", agent_id="", agent="", scope="all", space=""
    )
    with patch.object(sessions_api, "_require_auth"), \
         patch.object(sessions_api.web, "header", lambda *a, **k: None), \
         patch.object(sessions_api.web, "input", lambda **kwargs: params), \
         patch("agent.memory.get_conversation_store", lambda ws: stores[ws]), \
         patch("agent.workspace.project_store.get_project_map", lambda *a, **k: {}), \
         patch("agent.workspace.project_store.get_order", lambda: []), \
         patch("agent.workspace.session_prefs.members_index", lambda: {}), \
         patch.object(
             sessions_api, "_agent_badge",
             lambda p: {"id": p.id, "name": p.name, "avatar": ""},
         ), \
         patch("agent.registry.get_agent_registry") as registry:
        registry.return_value.list.return_value = profiles
        body = json.loads(sessions_api.SessionsHandler().GET())

    shared = next(s for s in body["sessions"] if s["session_id"] == "shared")
    assert len(shared["segments"]) == 2
