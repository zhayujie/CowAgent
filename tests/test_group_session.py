# encoding:utf-8
"""Group chats keep each person's own conversation unless sharing is asked for."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent.task import store as st
from config import conf

ROOT = Path(__file__).resolve().parents[1]


def test_every_channel_defaults_to_per_person():
    # A channel that falls back to True shares the group when nothing is configured.
    wrong = [
        str(path) for path in (ROOT / "channel").rglob("*.py")
        if '"group_shared_session", True' in path.read_text(encoding="utf-8")
    ]
    assert wrong == []


def test_base_group_session_is_not_the_private_one(monkeypatch):
    from bridge.context import ContextType
    from channel import chat_channel

    monkeypatch.setitem(conf(), "group_name_white_list", ["ALL_GROUP"])
    monkeypatch.delitem(conf(), "group_shared_session", raising=False)
    channel = chat_channel.ChatChannel.__new__(chat_channel.ChatChannel)
    channel.channel_type, channel.user_id, channel.name = "dingtalk", "bot", "bot"
    msg = SimpleNamespace(
        from_user_id="cid", actual_user_id="ann", other_user_id="cid", other_user_nickname="g",
        actual_user_nickname="Ann", to_user_id="bot", is_at=True, at_list=[], self_display_name="",
    )
    monkeypatch.setattr(channel, "stamp_instance_context", lambda context: None)
    context = channel._compose_context(ContextType.TEXT, "hi", isgroup=True, msg=msg)
    assert context["session_id"] == "ann:cid"


def test_a_follow_up_writes_the_result_to_both_chats(tmp_path):
    from agent.task import runner

    store = st.TaskStore(str(tmp_path / "tasks.db"))
    origin = {"channel_type": "feishu", "receiver": "g", "session_id": "ann:g"}
    written = []
    bridge = SimpleNamespace(remember_task_output=lambda session_id, *a, **kw: written.append(session_id))
    with patch.object(st, "_store", store), patch.object(runner, "_bridge_ref", bridge):
        task_id = store.create_task("report", "write it", origin=origin)["id"]
        for session_id in ("bob:g", "ann:g", "bob:g"):
            runner.reply_to_task(task_id, "add totals", conversation={
                "channel_type": "feishu", "session_id": session_id})
        runner._remember_in_origin(store.get_task(task_id), "done")
        assert written == ["ann:g", "bob:g"]
        assert "followers" not in store.get_task(task_id)["origin"]
