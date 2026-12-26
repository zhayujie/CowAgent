"""Personal Weixin progress, without a live login, model or wall-clock sleeps."""

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent.guest import contacts
from agent.protocol.cancel import CancelTokenRegistry
from bridge.agent_bridge import AgentBridge
from bridge.agent_event_handler import AgentEventHandler
from bridge.context import ContextType
from bridge.reply import Reply, ReplyType
from channel.file_cache import FileCache
from channel.weixin import progress
from channel.weixin.weixin_channel import WeixinChannel
from common import i18n
from config import conf


class Clock:
    now = 0

    def __init__(self):
        self.pending = []

    def timer(self, delay, callback):
        timer = Mock()
        timer.start.side_effect = lambda: self.pending.append((self.now + delay, timer, callback))
        return timer

    def advance(self, seconds):
        self.now += seconds
        for item in self.pending.copy():
            deadline, timer, callback = item
            if deadline <= self.now:
                self.pending.remove(item)
                if not timer.cancel.called:
                    callback()


@pytest.fixture
def wx(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(progress, "monotonic", lambda: clock.now)
    monkeypatch.setattr(progress, "Timer", clock.timer)
    monkeypatch.setattr(i18n, "get_language", lambda: "en")
    cls = WeixinChannel.__wrapped__
    monkeypatch.setattr(cls, "consume", lambda self: None)
    monkeypatch.setattr(cls, "_persist_context_tokens_locked", lambda self: None)
    monkeypatch.setattr(contacts, "resolve", lambda *_: contacts.Access(role=contacts.ADMIN))
    monkeypatch.setitem(conf(), "single_chat_prefix", [""])
    monkeypatch.setitem(conf(), "weixin_progress_interval", 0)
    channel = cls()
    channel.channel_type = "weixin"
    channel.clock = clock
    channel.api = Mock()
    channel._creds = {"weixin_progress_interval": 30}
    channel.sent = []
    channel.api.send_text.side_effect = lambda user, text, token, **kw: channel.sent.append((user, text, token))
    channel.files = FileCache()
    monkeypatch.setattr("channel.file_cache.get_file_cache", lambda: channel.files)

    def route(context):
        context["agent_id"] = context.get("bound_agent_id", "default")
        return context["agent_id"]

    bridge = AgentBridge.__new__(AgentBridge)
    bridge.route_context = route
    bridge.agent_registry = SimpleNamespace(default_agent_id="default")
    monkeypatch.setattr("bridge.bridge.Bridge", lambda: SimpleNamespace(get_agent_bridge=lambda: bridge))
    return channel


def incoming(wx, text, sender="alice"):
    n = len(wx._received_msgs) + 1
    wx._process_message({
        "message_type": 1, "message_id": n, "from_user_id": sender, "context_token": f"query-{n}",
        "item_list": [{"type": 1, "text_item": {"text": text}}],
    })


def start(wx, **kwargs):
    msg = SimpleNamespace(from_user_id="alice", other_user_id="alice", context_token="original")
    context = wx._compose_context(ContextType.TEXT, "work", msg=msg, channel=wx, agent_id="default", **kwargs)
    handler = AgentEventHandler(context)
    handler.start_progress(threading.Event())
    return handler


def emit(h, kind, **data):
    h.handle_event({"type": kind, "data": data})


def test_silent_turns_share_budget_with_assistant_text(wx):
    h = start(wx)
    for n in range(60):
        emit(h, "turn_start", turn=n + 1)
        emit(h, "reasoning_update", delta="private reasoning")
        emit(h, "message_end", tool_calls=[{"id": n}])
        for phase in ("start", "progress", "end"):
            emit(h, "tool_execution_" + phase, tool_call_id=n, tool_name="private",
                 arguments="private", message="private", result="private")
        wx.clock.advance(2)
    assert [s[1] for s in wx.sent] == [
        f"Running for {n}s · Last tool event 2s ago" for n in (30, 60, 90)
    ]
    for _ in range(10):
        emit(h, "message_update", delta="text")
        emit(h, "message_end", tool_calls=[{"id": "call"}])
    emit(h, "agent_end")
    wx.send(Reply(ReplyType.TEXT, "final"), h.context)
    wx.clock.advance(500)
    assert [s[1] for s in wx.sent[3:]] == ["text"] * 4 + ["final"]


def test_blocked_tool_query_bypasses_queue_and_preserves_media(wx, monkeypatch):
    h = start(wx)
    emit(h, "tool_execution_start", tool_call_id="one")
    emit(h, "tool_execution_start", tool_call_id="two")
    emit(h, "tool_execution_end", tool_call_id="one")
    wx.clock.advance(20)
    emit(h, "tool_execution_progress", tool_call_id="two", message="secret")
    wx.clock.advance(10)
    assert wx.sent == [("alice", "Running for 30s · Waiting for a tool · Last tool event 10s ago", "original")]
    wx.clock.advance(25)
    wx.files.add("alice", "private.jpg")
    monkeypatch.setattr(wx, "_wait_for_pending_media", Mock(side_effect=AssertionError))
    incoming(wx, " /PROGRESS ")
    assert wx.sent[-1] == ("alice", "Running for 55s · Waiting for a tool · Last tool event 35s ago", "query-1")
    assert wx.files.get("alice") and not wx.sessions
    wx.clock.advance(5)
    assert len(wx.sent) == 2
    wx.clock.advance(25)
    assert len(wx.sent) == 3
    h.progress.cancel.set()
    wx.clock.advance(60)
    incoming(wx, "/progress")
    assert len(wx.sent) == 4 and wx.sent[-1][1] == "No active task."
    emit(h, "agent_cancelled")
    assert not wx.progress._runs


def test_scope_and_access(wx, monkeypatch):
    h = start(wx)
    incoming(wx, "/progress", "bob")
    wx.bound_agent_id = "other"
    incoming(wx, "/progress")
    wx.bound_agent_id = ""
    wx.instance_id = "second"
    incoming(wx, "/progress")
    assert [s[1] for s in wx.sent] == ["No active task."] * 3
    wx.instance_id = ""
    for role in (contacts.GUEST, contacts.BLOCKED):
        monkeypatch.setattr(contacts, "resolve", lambda *_: contacts.Access(role=role))
        incoming(wx, "/progress")
    assert len(wx.sent) == 3 and not wx.sessions
    h.finish_progress()


@pytest.mark.parametrize("end", ["agent_end", "agent_cancelled", "error", "exception"])
def test_short_run_stops_even_if_timer_already_woke(wx, end):
    h = start(wx)
    callback = wx.clock.pending[0][2]
    wx.clock.advance(29)
    if end != "exception":
        emit(h, end)
    h.finish_progress()
    wx.clock.advance(100)
    callback()
    assert not wx.sent and not wx.progress._runs


def test_visible_text_delays_reminder_and_failure_does_not_retry(wx):
    h = start(wx)
    wx.clock.advance(29)
    emit(h, "message_update", delta="visible")
    emit(h, "message_end", tool_calls=[{"id": "call"}])
    wx.clock.advance(1)
    assert len(wx.sent) == 1
    wx.api.send_text.side_effect = RuntimeError("offline")
    wx.clock.advance(29)
    wx.clock.advance(500)
    assert wx.api.send_text.call_count == 2
    assert wx.api.send_text.call_args.kwargs == {"best_effort": True}
    h.finish_progress()


def test_concurrent_runs_finish_independently_and_cancel_survivor(wx, monkeypatch):
    registry = CancelTokenRegistry()
    monkeypatch.setattr("agent.protocol.get_cancel_registry", lambda: registry)
    runs = [start(wx), start(wx)]
    for h in runs:
        h.progress.cancel = registry.register(h.context["request_id"], session_id="alice")
    try:
        runs[0].finish_progress()
        registry.unregister(runs[0].context["request_id"])
        incoming(wx, "/progress")
        assert wx.sent[-1][1] == "Running for 0s"
        incoming(wx, "/cancel")
        assert runs[1].progress.cancel.is_set()
        wx.clock.advance(60)
        assert len(wx.sent) == 2
    finally:
        for h in runs:
            registry.unregister(h.context["request_id"])
            h.finish_progress()


def test_reminders_opt_in_and_foreground_only(wx):
    wx._creds.clear()
    h = start(wx)
    wx.clock.advance(1000)
    assert not wx.sent and not wx.clock.pending
    incoming(wx, "/progress")
    assert wx.sent[-1][1] == "Running for 1000s"
    h.finish_progress()
    for key in ("is_task", "is_scheduled_task", "is_delegated_task", "on_event"):
        assert start(wx, **{key: True}).progress is None


def test_split_text_cannot_spend_the_final_reply_slot(wx, monkeypatch):
    monkeypatch.setattr("channel.weixin.weixin_channel.TEXT_CHUNK_LIMIT", 4)
    monkeypatch.setattr("channel.weixin.weixin_channel.time.sleep", lambda _: None)
    h = start(wx)
    for text in ("A" * 24, "B" * 8):
        emit(h, "message_update", delta=text)
        emit(h, "message_end", tool_calls=[{"id": "call"}])
    wx.clock.advance(30)
    assert [s[1] for s in wx.sent] == ["AAAA"] * 6 + ["Running for 30s"]
    emit(h, "agent_end")
    wx.send(Reply(ReplyType.TEXT, "done"), h.context)
    assert len(wx.sent) == 8 and wx.sent[-1][1] == "done"


def test_disabled_reminders_preserve_text_batching(wx):
    wx._creds.clear()
    h = start(wx)
    for _ in range(10):
        emit(h, "message_update", delta="text")
        emit(h, "message_end", tool_calls=[{"id": "call"}])
    emit(h, "agent_end")
    assert [s[1] for s in wx.sent] == ["text"] * 7 + ["text\n\ntext\n\ntext"]


def test_progress_transport_is_single_attempt(wx, monkeypatch):
    from channel.weixin.weixin_api import WeixinApi
    from requests.exceptions import ConnectTimeout

    post = Mock(side_effect=ConnectTimeout())
    monkeypatch.setattr("requests.post", post)
    wx.api = WeixinApi()
    h = start(wx)
    wx.clock.advance(30)
    wx.clock.advance(60)
    assert post.call_count == 1 and post.call_args.kwargs["timeout"] == 3
    h.finish_progress()
