"""The recycle bin: soft-deleted sessions stay restorable, then purge on time."""

import os
import sys
import types

import pytest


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


@pytest.fixture
def store(tmp_path):
    from agent.memory.conversation_store import ConversationStore

    instance = ConversationStore(tmp_path / "history.db")
    for index in range(3):
        instance.append_messages(
            session_id=f"s{index}",
            channel_type="web",
            messages=[
                {"role": "user", "content": f"q{index}"},
                {"role": "assistant", "content": f"a{index}"},
            ],
        )
    return instance


def test_a_recycled_session_leaves_the_list_but_stays_in_the_bin(store):
    moved = store.recycle_session("s1", retention_months=1, now=1_700_000_000)
    assert moved["deleted_at"] == 1_700_000_000
    assert moved["expires_at"] > moved["deleted_at"]

    listed = store.list_sessions(channel_type="web")
    assert "s1" not in [s["session_id"] for s in listed["sessions"]]
    assert set(s["session_id"] for s in listed["sessions"]) == {"s0", "s2"}

    bin_rows = store.list_recycled_sessions()
    assert [s["session_id"] for s in bin_rows["sessions"]] == ["s1"]
    assert bin_rows["sessions"][0]["deleted_at"] == 1_700_000_000
    assert bin_rows["sessions"][0]["expires_at"] == moved["expires_at"]


def test_messages_survive_the_move_and_a_restore_puts_the_session_back(store):
    assert store.is_session_recycled("s0") is False
    store.recycle_session("s0", retention_months=2, now=1_700_000_000)
    assert store.is_session_recycled("s0") is True

    page = store.load_history_page("s0", page=1, page_size=10)
    assert len(page["messages"]) == 2

    assert store.restore_recycled_session("s0") is True
    assert store.is_session_recycled("s0") is False
    listed = [s["session_id"] for s in store.list_sessions(channel_type="web")["sessions"]]
    assert "s0" in listed
    assert store.list_recycled_sessions()["sessions"] == []


def test_recycling_a_missing_or_already_recycled_session_answers_none(store):
    assert store.recycle_session("nope", now=1_700_000_000) is None
    assert store.recycle_session("s0", now=1_700_000_000) is not None
    assert store.recycle_session("s0", now=1_700_000_100) is None


def test_expired_sessions_are_purged_with_their_messages(store):
    moved = store.recycle_session("s2", retention_months=1, now=1_700_000_000)
    assert store.purge_expired_recycled_sessions(now=moved["expires_at"] - 1) == []
    assert store.list_recycled_sessions()["total"] == 1

    assert store.purge_expired_recycled_sessions(now=moved["expires_at"]) == ["s2"]
    assert store.list_recycled_sessions()["total"] == 0
    assert "s2" not in store.list_session_ids(channel_type="web")
    assert store.load_history_page("s2", page=1, page_size=10)["messages"] == []


def test_a_never_setting_keeps_the_session_out_of_the_purge(store):
    store.set_recycle_retention_months(0)
    assert store.get_recycle_retention_months() == 0
    moved = store.recycle_session("s0", now=1_700_000_000)
    assert moved["expires_at"] == 0
    assert store.purge_expired_recycled_sessions(now=4_000_000_000) == []
    assert store.list_recycled_sessions()["total"] == 1


def test_the_retention_setting_defaults_to_one_month_and_validates(store):
    assert store.get_recycle_retention_months() == 1
    assert store.set_recycle_retention_months(24) == 24
    assert store.get_recycle_retention_months() == 24
    with pytest.raises(ValueError):
        store.set_recycle_retention_months(13)
    with pytest.raises(ValueError):
        store.set_recycle_retention_months("soon")


def test_an_entering_session_uses_the_retention_in_force(store):
    store.set_recycle_retention_months(36)
    moved = store.recycle_session("s1", now=1_700_000_000)
    assert moved["expires_at"] > moved["deleted_at"] + 365 * 86400 * 3 - 86400


def test_purge_all_clears_the_whole_bin(store):
    store.recycle_session("s0", now=1_700_000_000)
    store.recycle_session("s1", now=1_700_000_000)
    assert sorted(store.purge_all_recycled_sessions()) == ["s0", "s1"]
    assert store.list_recycled_sessions()["total"] == 0
    # The live session is untouched.
    assert [s["session_id"] for s in store.list_sessions(channel_type="web")["sessions"]] == ["s2"]


def test_calendar_month_math_clamps_to_the_end_of_a_shorter_month():
    from datetime import datetime
    from agent.memory.conversation_store import _add_months_epoch

    jan31 = int(datetime(2025, 1, 31, 12, 0, 0).timestamp())
    after = datetime.fromtimestamp(_add_months_epoch(jan31, 1))
    assert (after.year, after.month, after.day) == (2025, 2, 28)

    dec15 = int(datetime(2025, 12, 15, 12, 0, 0).timestamp())
    after = datetime.fromtimestamp(_add_months_epoch(dec15, 2))
    assert (after.year, after.month, after.day) == (2026, 2, 15)
