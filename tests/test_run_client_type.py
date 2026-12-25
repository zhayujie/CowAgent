# encoding:utf-8
"""Which channel and which app a run came from.

Every console client shares the "web" channel, so the app is recorded beside
it, and a database from before the columns existed gains them in place.
"""

import json
import sqlite3
import time
from types import SimpleNamespace

import pytest
import web

from agent.memory import conversation_store as cs
from bridge.agent_bridge import AgentBridge
from channel.web.api import devices as devices_api
from common.utils import clear_agent_run_id

DESKTOP_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) CowAgent/1.0 Chrome/120.0 Electron/28.0 Safari/537.36"
BROWSER_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Version/17.0 Safari/604.1"


def _old_database(path):
    """The runs table as it was before the columns were added."""
    conn = sqlite3.connect(str(path))
    conn.executescript(cs._RUNS_DDL)
    conn.execute("INSERT INTO runs (run_id, session_id, started_at) VALUES ('old', 's1', 100)")
    conn.commit()
    conn.close()


def test_an_existing_database_gains_the_columns_and_keeps_its_runs(tmp_path):
    db = tmp_path / "index.db"
    _old_database(db)
    for _ in range(2):  # opening it again changes nothing
        store = cs.ConversationStore(db)
        assert store._runs_ready is True
    old = store.get_run("old")
    assert (old["channel_type"], old["client_type"]) == ("", "")
    store.create_run("new", session_id="s1", channel_type="web", client_type="ios")
    new = store.get_run("new")
    assert (new["channel_type"], new["client_type"]) == ("web", "ios")
    assert len(store.list_runs(session_id="s1")) == 2


def test_a_version_without_the_columns_can_still_write(tmp_path):
    store = cs.ConversationStore(tmp_path / "index.db")
    conn = sqlite3.connect(str(tmp_path / "index.db"))
    conn.execute("INSERT INTO runs (run_id, session_id, started_at) VALUES ('r', 's1', 100)")
    conn.commit()
    conn.close()
    assert store.get_run("r")["client_type"] == ""


@pytest.mark.parametrize("context, expected", [
    ({"channel_type": "web", "client_type": "desktop"}, ("web", "desktop")),
    ({"channel_type": "feishu"}, ("feishu", "")),
    (None, ("", "")),
])
def test_a_turn_records_where_it_came_from(tmp_path, context, expected):
    store = cs.ConversationStore(tmp_path / "index.db")
    bridge = SimpleNamespace(get_conversation_store=lambda agent_id=None: store)
    run_id, token, _ = AgentBridge._begin_run(bridge, "s1", "", context)
    clear_agent_run_id(token)
    run = store.get_run(run_id)
    assert (run["channel_type"], run["client_type"]) == expected


@pytest.mark.parametrize("named, device, env, expected", [
    ("ios", None, {}, "ios"),
    # Apps that predate the field: the paired device, then the headers.
    (None, "android", {}, "android"),
    (None, None, {"HTTP_X_COW_DESKTOP_TOKEN": "t"}, "desktop"),
    (None, None, {"HTTP_USER_AGENT": DESKTOP_UA}, "desktop"),
    (None, "other", {"HTTP_USER_AGENT": BROWSER_UA}, "web"),
    (None, None, {"HTTP_USER_AGENT": BROWSER_UA}, "web"),
    (None, None, {"HTTP_USER_AGENT": "okhttp/4.12"}, "other"),
    # Anything else a client claims is not taken at its word.
    ("toaster", None, {"HTTP_USER_AGENT": BROWSER_UA}, "web"),
    (["ios"], None, {"HTTP_USER_AGENT": BROWSER_UA}, "web"),
])
def test_the_app_behind_a_request(monkeypatch, named, device, env, expected):
    monkeypatch.setattr(web, "ctx", SimpleNamespace(env=env))
    monkeypatch.setattr(devices_api, "_current_device_token", lambda: "")
    monkeypatch.setattr(devices_api.devices, "verify",
                        lambda token, ip="": {"platform": device} if device else None)
    assert devices_api.request_client_type(named) == expected


def test_a_message_keeps_the_web_channel_and_names_its_app(monkeypatch):
    from channel.web.core.channel import WebChannel

    channel = WebChannel()
    monkeypatch.setattr(channel, "channel_type", "web")  # set by the channel factory
    seen = []
    monkeypatch.setattr(channel, "produce", seen.append)
    monkeypatch.setattr(web, "ctx", SimpleNamespace(env={}, get=lambda key, default=None: {}))
    monkeypatch.setattr(web, "data", lambda: json.dumps({
        "session_id": "s-client", "message": "hi", "stream": False, "client_type": "ios",
    }).encode())
    assert json.loads(channel.post_message())["status"] == "success"
    for _ in range(100):
        if seen:
            break
        time.sleep(0.01)
    assert (seen[0]["channel_type"], seen[0]["client_type"]) == ("web", "ios")
