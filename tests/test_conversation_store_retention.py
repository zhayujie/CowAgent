"""Retention cleanup of ConversationStore: expiry by channel, runs cascade, guards."""

import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.memory.conversation_store import (
    RETENTION_CHANNEL_TYPES,
    ConversationStore,
)


def _user(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def _assistant(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def _seed(store, sid, channel, days_old=0, run_id=None):
    """Create a session with one turn and back-date its activity."""
    store.append_messages(
        sid, [_user("hi"), _assistant("hello")], channel_type=channel
    )
    if days_old:
        _backdate(store._db_path, sid, days_old)
    if run_id:
        _insert_run(store._db_path, store._agent_id, sid, run_id)


def _backdate(db_path, sid, days_old):
    past = int(time.time()) - days_old * 86400
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE sessions SET last_active = ?, created_at = ? WHERE session_id = ?",
            (past, past, sid),
        )
        conn.commit()
    finally:
        conn.close()


def _insert_run(db_path, agent_id, sid, run_id):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT OR IGNORE INTO runs (run_id, agent_id, session_id, status, started_at)"
            " VALUES (?, ?, ?, 'finished', ?)",
            (run_id, agent_id, sid, int(time.time())),
        )
        conn.commit()
    finally:
        conn.close()


def _count(db_path, table, sid):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE session_id = ?", (sid,)
        ).fetchone()[0]
    finally:
        conn.close()


def _has_session(store, sid):
    return any(
        s["session_id"] == sid for s in store.list_sessions(page_size=10 ** 6)["sessions"]
    )


def _store(tmp_path, agent_id=""):
    return ConversationStore(Path(tmp_path) / "index.db", agent_id=agent_id)


def test_expired_third_party_session_is_removed(tmp_path):
    store = _store(tmp_path)
    _seed(store, "feishu_group", "feishu", days_old=40)

    assert store.cleanup_old_sessions(max_age_days=30) == 1
    assert not _has_session(store, "feishu_group")
    assert _count(store._db_path, "messages", "feishu_group") == 0


def test_recent_third_party_session_survives(tmp_path):
    store = _store(tmp_path)
    _seed(store, "feishu_fresh", "feishu", days_old=5)

    assert store.cleanup_old_sessions(max_age_days=30) == 0
    assert _has_session(store, "feishu_fresh")


def test_internal_channel_types_are_never_touched(tmp_path):
    """web, task, agent and untyped sessions are internal state, not history."""
    store = _store(tmp_path)
    _seed(store, "web_old", "web", days_old=400)
    _seed(store, "task_old", "task", days_old=400)
    _seed(store, "agent_old", "agent", days_old=400)
    _seed(store, "untyped_old", "", days_old=400)

    assert store.cleanup_old_sessions(max_age_days=1) == 0
    for sid in ("web_old", "task_old", "agent_old", "untyped_old"):
        assert _has_session(store, sid), sid


def test_retention_list_covers_every_external_channel(tmp_path):
    """Every third-party IM and API channel is eligible; nothing else is."""
    store = _store(tmp_path)
    for i, channel in enumerate(RETENTION_CHANNEL_TYPES):
        _seed(store, f"ext-{i}", channel, days_old=40)

    assert store.cleanup_old_sessions(max_age_days=30) == len(RETENTION_CHANNEL_TYPES)
    for i, channel in enumerate(RETENTION_CHANNEL_TYPES):
        assert not _has_session(store, f"ext-{i}"), channel


def test_every_factory_channel_is_covered(tmp_path):
    """Anchor the allowlist to the factory, so a new channel cannot be missed.

    Iterating RETENTION_CHANNEL_TYPES above only proves it is self-consistent;
    the names a channel is actually stored under come from channel_factory's
    routing, so that is what has to match.
    """
    import re
    from pathlib import Path

    factory = Path(__file__).resolve().parent.parent / "channel" / "channel_factory.py"
    source = factory.read_text(encoding="utf-8")
    from common import const

    routed = set(re.findall(r'channel_type == "([a-z0-9_]+)"', source))
    # const.NAME routes are written as constants; resolve each to its literal,
    # which is the name the channel is stored under.
    for name in re.findall(r"channel_type == const\.([A-Z0-9_]+)", source):
        routed.add(getattr(const, name))

    internal = {"web", "terminal"}
    external = routed - internal
    missing = external - set(RETENTION_CHANNEL_TYPES)
    assert not missing, f"factory channels missing from retention: {sorted(missing)}"
    for channel in ("wechatmp", "wechatmp_service", "wechatcom_app"):
        assert channel in RETENTION_CHANNEL_TYPES, channel


def test_wechat_public_and_enterprise_channels_are_pruned(tmp_path):
    store = _store(tmp_path)
    for sid, channel in (
        ("mp", "wechatmp"),
        ("mp_svc", "wechatmp_service"),
        ("com_app", "wechatcom_app"),
    ):
        _seed(store, sid, channel, days_old=40)

    assert store.cleanup_old_sessions(max_age_days=30) == 3
    for sid in ("mp", "mp_svc", "com_app"):
        assert not _has_session(store, sid), sid


def test_internal_types_are_not_in_the_retention_list():
    for internal in ("web", "task", "agent", ""):
        assert internal not in RETENTION_CHANNEL_TYPES


def test_runs_of_a_removed_session_are_deleted(tmp_path):
    """Runs would otherwise outlive the conversation as unbounded orphans."""
    store = _store(tmp_path)
    _seed(store, "qq_old", "qq", days_old=40, run_id="run-1")

    assert _count(store._db_path, "runs", "qq_old") == 1
    assert store.cleanup_old_sessions(max_age_days=30) == 1
    assert _count(store._db_path, "runs", "qq_old") == 0


def test_dry_run_counts_without_deleting(tmp_path):
    store = _store(tmp_path)
    _seed(store, "wx_old", "weixin", days_old=40)

    assert store.cleanup_old_sessions(max_age_days=30, dry_run=True) == 1
    assert _has_session(store, "wx_old")
    assert _count(store._db_path, "messages", "wx_old") == 2


def test_non_positive_retention_deletes_nothing(tmp_path):
    """A 0/negative setting must mean 'disabled', never 'wipe everything'."""
    store = _store(tmp_path)
    _seed(store, "api_old", "openai_api", days_old=400)

    assert store.cleanup_old_sessions(max_age_days=0) == 0
    assert store.cleanup_old_sessions(max_age_days=-5) == 0
    assert _has_session(store, "api_old")


def test_invalid_retention_disables_cleanup(tmp_path):
    """A malformed value must not turn into "delete at 30 days"."""
    store = _store(tmp_path)
    _seed(store, "feishu_old", "feishu", days_old=400)

    assert store.cleanup_old_sessions(max_age_days="not-a-number") == 0
    assert _has_session(store, "feishu_old")


def test_unset_config_disables_cleanup(tmp_path, monkeypatch):
    """No setting configured must mean "off", not "fall back to 30 days"."""
    import config

    store = _store(tmp_path)
    _seed(store, "feishu_old", "feishu", days_old=400)

    class _Conf(dict):
        pass

    monkeypatch.setattr(config, "conf", lambda: _Conf())
    assert store.cleanup_old_sessions() == 0
    assert _has_session(store, "feishu_old")


def test_explicit_none_disables_cleanup(tmp_path, monkeypatch):
    import config

    store = _store(tmp_path)
    _seed(store, "feishu_old2", "feishu", days_old=400)

    monkeypatch.setattr(config, "conf", lambda: {"conversation_max_age_days": None})
    assert store.cleanup_old_sessions() == 0
    assert _has_session(store, "feishu_old2")


def test_cleanup_is_scoped_to_one_agent(tmp_path):
    """One handle sees one Agent's rows even though the file is shared."""
    db = Path(tmp_path) / "index.db"
    a = ConversationStore(db, agent_id="")
    b = ConversationStore(db, agent_id="bot-two")
    _seed(a, "sess-default", "feishu", days_old=40)
    _seed(b, "sess-two", "feishu", days_old=40)

    assert a.cleanup_old_sessions(max_age_days=30) == 1
    assert not _has_session(a, "sess-default")
    assert _has_session(b, "sess-two")


def test_formats_and_channel_cutoff_use_last_active(tmp_path):
    """An old session still in use must not expire: retention is by activity."""
    store = _store(tmp_path)
    _seed(store, "chatty", "feishu", days_old=90)
    store.append_messages("chatty", [_user("still here")], channel_type="feishu")

    assert store.cleanup_old_sessions(max_age_days=30) == 0
    assert _has_session(store, "chatty")
