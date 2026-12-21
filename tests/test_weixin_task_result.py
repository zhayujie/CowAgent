"""Recover missed Weixin results from the task store, without a model or IM."""

from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent.guest import contacts
from agent.routing import AgentRouter
from agent.task import runner, targets
from agent.task import store as st
from bridge.agent_bridge import AgentBridge
from bridge.reply import Reply, ReplyType
from channel.file_cache import FileCache
from channel.weixin.weixin_channel import TEXT_CHUNK_LIMIT, WeixinChannel
from common import i18n
from config import conf


@pytest.fixture
def chat(tmp_path, monkeypatch):
    store = st.TaskStore(str(tmp_path / "tasks.db"))
    monkeypatch.setattr(st, "_store", store)
    monkeypatch.setattr(i18n, "get_language", lambda: "en")
    monkeypatch.setitem(conf(), "single_chat_prefix", [""])
    cls = WeixinChannel.__wrapped__
    monkeypatch.setattr(cls, "consume", lambda self: None)
    wx = cls()
    wx.channel_type = "weixin"
    wx.instance_id = "personal"
    wx.api = Mock()
    wx.api.send_text.return_value = {"ret": 0}
    wx._persist_context_tokens_locked = Mock()
    files = FileCache()
    monkeypatch.setattr("channel.file_cache.get_file_cache", lambda: files)
    monkeypatch.setattr("channel.channel_instances.cached_channel_instances", lambda _: [])
    monkeypatch.setattr(contacts, "_record", Mock())
    monkeypatch.setattr("agent.plugin.resolve_identity", lambda **kw: None)
    registry = SimpleNamespace(default_agent_id="writer")
    bridge = AgentBridge.__new__(AgentBridge)
    bridge.agent_registry = registry
    bridge.agent_router = AgentRouter(registry)
    monkeypatch.setattr("bridge.bridge.Bridge", lambda: SimpleNamespace(get_agent_bridge=lambda: bridge))
    ids = count(1)

    def send(text="/result #1", user="alice", token="fresh", **item):
        wx._process_message({
            "message_type": 1, "message_id": next(ids), "from_user_id": user, "context_token": token,
            "item_list": [{"type": 1, "text_item": {"text": text}, **item}],
        })

    return SimpleNamespace(store=store, wx=wx, files=files, send=send, out=wx.api.send_text, bridge=bridge)


def create(chat, **changes):
    origin = dict(channel_type="weixin", instance_id="personal", receiver="alice", is_group=False,
                  session_id="alice", agent_id="writer", by_admin=True, context_summary="private context")
    origin.update(changes)
    return chat.store.create_task("Report", "private prompt", agent_id="writer", source=st.SOURCE_CHAT, origin=origin)


def test_recover_after_refused_push_without_rerun_or_marking_read(chat, monkeypatch):
    create(chat)
    task, = chat.store.claim_next(1)
    monkeypatch.setattr(runner, "_remember_in_origin", Mock())
    monkeypatch.setattr("agent.task.notify._post_webhook", Mock())
    monkeypatch.setattr("agent.tools.scheduler.integration._resolve_delivery_channel", lambda *_: chat.wx)
    chat.wx._context_tokens["alice"] = "old"
    chat.out.return_value = {"ret": 1}
    body = "Report\n\n![archive](file:///example.png)"
    runner.TaskRunner()._finish(task, Reply(ReplyType.TEXT, body))
    assert chat.out.call_count == 1 and chat.out.call_args.args[2] == "old"
    before = chat.store.get_task(1)
    assert before["status"] == st.DONE and before["run_count"] == 1
    chat.out.return_value = {"ret": 0}
    chat.files.add("alice", "pending.png")
    chat.wx._wait_for_pending_media = Mock(side_effect=AssertionError)
    chat.send(" /ReSuLt #1 ")
    chat.out.assert_called_with("alice", "Task #1 result\n\n" + body, "fresh")
    assert chat.files.get("alice") and chat.store.get_task(1) == before
    assert chat.store.count_unread_results() == 1
    chat.wx.api.send_image_item.assert_not_called()


def test_exact_pages_survive_restart_and_reject_a_new_completion(chat, monkeypatch):
    create(chat)
    body = "one\n📝中文 " * 1250
    chat.store.update_task(1, status=st.DONE, result=body, finished_at=100)
    command = "/result 1"
    parts = []
    while True:
        chat.send(command)
        text = chat.out.call_args.args[1]
        assert len(text) <= TEXT_CHUNK_LIMIT and chat.out.call_count == len(parts) + 1
        header, part = text.split("\n\n", 1)
        parts.append(part)
        if "Next: " not in header:
            break
        command = header.split("Next: ")[1]
        monkeypatch.setattr(st, "_store", st.TaskStore(chat.store.db_path))
        assert len(parts) < 5
    assert len(parts) > 1 and "".join(parts) == body
    chat.store.update_task(1, result="different" * 1500, finished_at=101)
    chat.send(command)
    assert "Start again with /result 1" in chat.out.call_args.args[1]


@pytest.mark.parametrize("other", [
    {"session_id": "different"}, {"receiver": "bob"}, {"agent_id": "other"},
    {"instance_id": "work"}, {"channel_type": "feishu"}, {"is_group": True},
    {"by_admin": False}, {"silent": True},
])
def test_mismatched_origin_looks_like_missing_task(chat, other):
    create(chat, **other)
    chat.store.update_task(1, status=st.DONE, result="private")
    chat.send()
    chat.send("/result 999")
    assert [c.args[1] for c in chat.out.call_args_list] == ["No matching task in this chat."] * 2


def test_moving_notify_target_does_not_grant_access_to_old_reply(chat):
    task = create(chat)
    target = dict(task["origin"], receiver="bob", session_id="bob")
    chat.store.update_task(1, status=st.DONE, result="private", origin=targets.apply_target(task["origin"], target))
    for user in ("alice", "bob"):
        chat.send(user=user)
        assert chat.out.call_args.args[1] == "No matching task in this chat."


@pytest.mark.parametrize("fields", [
    {"notify_level": "silent"}, {"notify_level": "action_only"}, {"source": st.SOURCE_SCHEDULE},
    {"source": st.SOURCE_MANUAL}, {"agent_id": "other"},
])
def test_unrelated_tasks_are_hidden(chat, fields):
    create(chat)
    chat.store.update_task(1, status=st.DONE, result="private", **fields)
    chat.send()
    assert chat.out.call_args.args[1] == "No matching task in this chat."


@pytest.mark.parametrize("status", [st.QUEUED, st.RUNNING, st.WAITING, st.FAILED, st.CANCELLED, st.STOPPING])
def test_nonfinal_or_failed_round_never_replays_an_earlier_result(chat, status):
    create(chat)
    chat.store.update_task(1, status=status, result="private old result", error="private error")
    chat.send()
    text = chat.out.call_args.args[1]
    assert "#1" in text and "private" not in text


def test_no_fallback_to_cached_token_or_default_agent_or_guest(chat, monkeypatch):
    create(chat)
    chat.store.update_task(1, status=st.DONE, result="private")
    chat.wx._context_tokens["alice"] = "old"
    chat.send(token="")
    chat.wx.bound_agent_id = "disabled"
    chat.send()
    chat.wx.bound_agent_id = ""
    for role in (contacts.GUEST, contacts.BLOCKED):
        monkeypatch.setattr("agent.plugin.resolve_identity", lambda **kw: {"role": role})
        chat.send()
    chat.out.assert_not_called()


def test_bad_commands_and_store_error_do_not_invoke_agent(chat, monkeypatch):
    for text in ("/result", "/result -1", "/result 9223372036854775808", "/result 12 delete"):
        chat.send(text)
        assert "Usage" in chat.out.call_args.args[1]
    monkeypatch.setattr(chat.store, "get_task", Mock(side_effect=RuntimeError("private")))
    chat.send()
    assert chat.out.call_args.args[1] == "Task lookup unavailable. Try again later."


def test_other_text_and_quoted_replies_stay_on_chat_path(chat):
    chat.wx.produce = Mock()
    chat.send("/results summary")
    chat.send("/result 1", ref_msg={"title": "quoted"})
    assert chat.wx.produce.call_count == 2
    chat.out.assert_not_called()


def test_a_refused_read_can_be_requested_again_with_a_fresh_token(chat):
    create(chat)
    chat.store.update_task(1, status=st.DONE, result="report")
    chat.out.return_value = {"ret": 1}
    with pytest.raises(RuntimeError, match="rejected"):
        chat.send()
    chat.out.return_value = {"ret": 0}
    chat.send(token="new")
    chat.out.assert_called_with("alice", "Task #1 result\n\nreport", "new")
    assert chat.out.call_count == 2


def test_each_page_rechecks_access_and_task_existence(chat):
    create(chat)
    chat.store.update_task(1, status=st.DONE, result="x" * 5000, finished_at=100)
    chat.send()
    command = chat.out.call_args.args[1].split("Next: ")[1].splitlines()[0]
    chat.send(command, user="bob")
    assert chat.out.call_args.args[1] == "No matching task in this chat."
    chat.store.delete_task(1)
    chat.send(command)
    assert chat.out.call_args.args[1] == "No matching task in this chat."


def test_empty_completion_has_no_placeholder_or_old_output(chat, monkeypatch):
    create(chat)
    chat.store.update_task(1, status=st.DONE, result="")
    monkeypatch.setattr(i18n, "get_language", lambda: "zh")
    chat.send()
    assert chat.out.call_args.args[1] == "任务 #1 已完成，没有文本结果。"


def test_use_live_bridge_route_instead_of_a_second_router(chat, monkeypatch):
    create(chat)
    chat.store.update_task(1, status=st.DONE, result="report")
    # A newly loaded registry can differ from the one serving this chat.
    other = AgentRouter(SimpleNamespace(default_agent_id="other"))
    monkeypatch.setattr("agent.routing.get_agent_router", lambda: other)
    monkeypatch.setitem(conf(), "image_create_prefix", ["/"])
    chat.send()
    chat.out.assert_called_once_with("alice", "Task #1 result\n\nreport", "fresh")
    assert not chat.wx.sessions


def test_routing_failure_never_falls_back_to_a_bare_session(chat, monkeypatch):
    create(chat)
    chat.store.update_task(1, status=st.DONE, result="private")
    monkeypatch.setattr(chat.bridge, "route_context", Mock(side_effect=RuntimeError("offline")))
    monkeypatch.setattr("agent.routing.get_agent_router", lambda: chat.bridge.agent_router)
    chat.send()
    chat.out.assert_not_called()
    assert not chat.wx.sessions


def test_already_composed_session_is_used_for_lookup_and_reply(chat):
    from bridge.context import ContextType
    from channel.weixin.weixin_message import WeixinMessage

    create(chat, session_id="selected")
    chat.store.update_task(1, status=st.DONE, result="selected result")
    msg = WeixinMessage({"from_user_id": "alice", "context_token": "fresh",
                         "item_list": [{"type": 1, "text_item": {"text": "/result 1"}}]})
    ctx = chat.wx._compose_context(ContextType.TEXT, msg.content, msg=msg, isgroup=False)
    ctx["session_id"] = "selected"
    chat.wx.send = Mock()
    chat.wx.produce(ctx)
    assert not chat.wx.sessions
    reply, target = chat.wx.send.call_args.args
    assert target is ctx and reply.content.endswith("selected result")
