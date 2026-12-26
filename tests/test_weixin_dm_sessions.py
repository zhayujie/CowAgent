"""Exercise the personal WeChat ingress, queue, live task ownership and durable history."""

from concurrent.futures import ThreadPoolExecutor
from itertools import count
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from agent.guest import contacts
from agent.memory.conversation_store import ConversationStore
from agent.protocol import get_cancel_registry
from agent.registry import AgentRegistry
from agent.routing import AgentRouter
from agent.task import overview, runner, store
from agent.task.origin import origin_from_context
from agent.tools.scheduler import integration
from agent.tools.scheduler.scheduler_tool import SchedulerTool
from agent.tools.task.task import TaskTool
from agent.workspace import session_prefs
from bridge.agent_bridge import AgentBridge
from bridge.bridge import Bridge
from bridge.reply import Reply, ReplyType
from channel import im_sessions
from channel.channel_factory import create_channel
from channel.file_cache import FileCache
from channel.weixin.weixin_message import WeixinMessage
from config import conf


def raw(text, user="alice", mid=None):
    return {"message_type": 1, "from_user_id": user, "to_user_id": "bot",
            "message_id": mid, "item_list": [{"type": 1, "text_item": {"text": text}}]}


@pytest.fixture
def dm(tmp_path, monkeypatch):
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    monkeypatch.setitem(conf(), "weixin_dm_sessions", True)
    monkeypatch.setitem(conf(), "single_chat_prefix", [""])
    monkeypatch.setattr("agent.guest.store._db_path", lambda: str(tmp_path / "contacts.db"))
    monkeypatch.setattr(session_prefs, "_store_file", lambda: str(tmp_path / "prefs.json"))
    monkeypatch.setattr("channel.file_cache._file_cache", FileCache())
    tasks = store.TaskStore(str(tmp_path / "tasks.db"))
    monkeypatch.setattr(store, "_store", tasks)
    history = ConversationStore(tmp_path / "history.db")
    bridge = AgentBridge.__new__(AgentBridge)
    bridge.agent_registry = AgentRegistry.from_config({"agent_workspace": str(tmp_path)})
    bridge.agent_router = AgentRouter(bridge.agent_registry)
    bridge.get_conversation_store = lambda agent_id=None: history
    bridge.get_cached_agent = lambda *a, **kw: None
    monkeypatch.setattr(Bridge(), "_agent_bridge", bridge)
    monkeypatch.setattr(runner, "_get_bridge", lambda: bridge)
    # Drain the real ChatChannel queue manually for deterministic interleavings.
    monkeypatch.setattr("channel.chat_channel.ChatChannel.consume", lambda self: None)
    sequence = count()
    sent = []

    def start(instance="weixin"):
        ch = create_channel("weixin", instance_id=instance)
        ch.api = Mock(cdn_base_url="offline")
        ch.api.send_text.side_effect = lambda user, text, token: sent.append((user, text)) or {"ret": 0}
        ch._context_tokens = {"alice": "fake", "bob": "fake"}
        monkeypatch.setattr(integration, "_resolve_delivery_channel", lambda *args: ch)

        def inbound(text, user="alice"):
            ch._process_message(raw(text, user, next(sequence)))

        def take():
            pending = [q for q, _ in ch.sessions.values() if not q.empty()]
            assert len(pending) == 1
            return pending[0].get_nowait()

        return SimpleNamespace(ch=ch, send=inbound, take=take, sent=sent, tasks=tasks,
                               history=history, start=start, bridge=bridge)
    return start()


def test_switch_restart_resume_and_permissions(dm):
    session_prefs.set_prefs("alice", "default", permission="read-only")
    dm.send("travel")
    a = dm.take()
    dm.send("/session new Expenses")
    dm.send("receipt")
    b = dm.take()
    assert a["session_id"] == "alice" and im_sessions.number(b["session_id"]) == 2
    assert b["receiver"] == b["msg"].actual_user_id == a["receiver"] == "alice"
    assert b["agent_id"] == a["agent_id"] == "default"
    assert b["delegated_permission_mode"] == "read-only"
    assert b["delegated_project_origin"] == ("alice", "default")
    assert contacts.resolve(a).role == contacts.resolve(b).role == contacts.ADMIN
    assert contacts.store.contact_by_receiver("weixin", "alice")["session_id"] == "alice"
    resumed = dm.start()
    resumed.send("/session new Expenses")
    resumed.send("/session use 99")
    resumed.send("/session use alice")
    resumed.send("/session list")
    assert "* #2 Expenses" in dm.sent[-1][1] and "#3" not in dm.sent[-1][1]
    resumed.send("still B")
    assert resumed.take()["session_id"] == b["session_id"]
    resumed.send("/session use 1")
    resumed.send("back")
    assert resumed.take()["session_id"] == a["session_id"]


def test_owner_scope_and_concurrent_commands(dm):
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda _: dm.send("/session new Same"), range(8)))
    dm.send("/session list")
    assert dm.sent[-1][1].count("Same") == 1
    dm.send("A")
    first = dm.take()
    dm.send("/session list", "bob")
    assert "Same" not in dm.sent[-1][1]
    dm.send("/session new Same", "bob")
    dm.send("B", "bob")
    second = dm.take()
    other = dm.start("other")
    other.send("/session new Same")
    other.send("C")
    assert len({first["session_id"], second["session_id"], other.take()["session_id"]}) == 3


def test_inflight_and_batch_media_do_not_cross_switch(dm, tmp_path, monkeypatch):
    path = tmp_path / "report.txt"
    path.write_text("synthetic")
    started, release = Event(), Event()

    def download(*args):
        started.set()
        assert release.wait(5)
        return str(path)

    monkeypatch.setattr(WeixinMessage, "_download_media", download)
    media = raw("", mid=87)
    media["item_list"] = [{"type": 4, "file_item": {"file_name": path.name}}]
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(dm.ch._process_message, media)
        assert started.wait(5)
        dm.send("/session new B")
        release.set()
        future.result()
    dm.send("B")
    assert dm.take().content == "B"
    dm.send("/session use 1")
    dm.send("/cancel")
    dm.send("A")
    assert str(path) in dm.take().content
    dm.send("next")
    assert dm.take().content == "next"
    switch = raw("/session use 2", mid=88)
    batch = [raw("A2", mid=89), switch, raw("B2", mid=90), dict(media, message_id=91)]
    for item in dm.ch._order_msgs(batch):
        dm.ch._process_message(item)
    a, b = [q.get_nowait() for q, _ in dm.ch.sessions.values() if not q.empty()]
    assert {a.content.splitlines()[0], b.content.splitlines()[0]} == {"A2", "B2"}
    assert [c.content.splitlines()[0] for c in (a, b) if str(path) in c.content] == ["B2"]


def test_late_task_approval_cancel_and_history(dm):
    dm.send("/session new A")
    dm.send("first")
    a = dm.take()
    origin = origin_from_context(a)
    task = dm.tasks.create_task("travel", "budget", origin=origin, agent_id="default")
    approval = dm.tasks.create_approval(0, "Proceed?", origin=origin)
    dm.send("/session use 1")
    dm.send("other")
    b = dm.take()
    with patch("agent.task.approval.decide") as decide:
        dm.send("approve " + str(approval["id"]))
        decide.assert_not_called()
        assert all(q.empty() for q, _ in dm.ch.sessions.values())
    tool = TaskTool()
    tool.context = SimpleNamespace(_current_context=b)
    cancel = {"action": "cancel", "task_id": task["id"]}
    assert tool.execute(cancel).status != "success"
    assert not overview.conversation_tasks(overview.conversation_of(b))
    runner.deliver_result(dict(task, result="late-budget"))
    assert dm.sent[-1][0] == "alice" and dm.sent[-1][1].startswith("[#2]")
    assert "late-budget" in str(dm.history.load_messages(a["session_id"]))
    assert not dm.history.load_messages(b["session_id"])
    registry = get_cancel_registry()
    one = registry.register("dm-first", session_id=a["session_id"])
    two = registry.register("dm-second", session_id=b["session_id"])
    try:
        dm.send("/cancel")
        assert two.is_set() and not one.is_set()
    finally:
        registry.unregister("dm-first")
        registry.unregister("dm-second")
    dm.send("/session use 2")
    with patch("agent.task.approval.decide") as decide:
        dm.send("approve " + str(approval["id"]))
        decide.assert_called_once()
    tool.context._current_context = a
    assert tool.execute(cancel).status == "success"


def test_scheduled_result_and_mutation_are_scoped(dm, monkeypatch):
    dm.send("/session new B")
    dm.send("remind me")
    b = dm.take()
    tool = SchedulerTool({"channel_type": "weixin"})
    tool.current_context = b
    tool.task_store = Mock()
    tool._create_task(name="receipt", message="due", schedule_type="interval", schedule_value="3600")
    task = tool.task_store.add_task.call_args.args[0]
    assert task["action"]["notify_session_id"] == b["session_id"]
    tool.task_store.get_task.return_value = task
    assert tool._owned_task(task["id"])[0] == task
    dm.send("/session use 1")
    dm.send("other")
    tool.current_context = dm.take()
    assert tool._owned_task(task["id"])[0] is None
    monkeypatch.setitem(conf(), "scheduler_inject_send_message", True)
    assert integration._execute_send_message(task, dm.bridge, "default")
    assert dm.sent[-1] == ("alice", "[#2] due")
    assert "due" in str(dm.history.load_messages(b["session_id"]))
    assert not dm.history.load_messages("alice")


def test_fail_closed_and_disabled(dm, monkeypatch):
    with patch.object(contacts, "resolve", return_value=contacts.Access(role=contacts.BLOCKED)):
        dm.send("/session new blocked")
    assert not dm.sent
    with patch.object(im_sessions, "select", side_effect=OSError("disk")):
        dm.send("private")
    assert not dm.ch.sessions
    monkeypatch.setitem(conf(), "weixin_dm_sessions", False)
    dm.send("/session new old")
    old = dm.take()
    assert old["session_id"] == "alice" and old.content == "/session new old"
    dm.ch.send(Reply(ReplyType.TEXT, "unchanged"), old)
    assert dm.sent[-1] == ("alice", "unchanged")


def test_namespaced_session_and_quote_boundary(dm, monkeypatch):
    from channel.channel_instances import scoped_session_id

    instance = SimpleNamespace(instance_id="weixin", session_namespace=True)
    monkeypatch.setattr("channel.channel_instances.cached_channel_instances", lambda _: [instance])
    dm.send("original")
    base = scoped_session_id("weixin", "alice")
    assert dm.take()["session_id"] == base
    dm.send("/session new Work")
    dm.send("work")
    b = dm.take()
    assert im_sessions.number(b["session_id"]) == 2
    assert b["session_id"].startswith('channel:["weixin",')
    assert b["dm_base_session"] == base
    assert dm.ch._compose_context(b.type, "voice", **b.kwargs)["session_id"] == b["session_id"]
    quoted = raw("continue", mid=888)
    quoted["item_list"][0]["ref_msg"] = {"message_item": {"type": 1, "text_item": {"text": "[#1] secret"}}}
    dm.ch._process_message(quoted)
    assert all(q.empty() for q, _ in dm.ch.sessions.values())
    assert "secret" not in dm.sent[-1][1]
    dm.send("/session use 1")
    dm.send("returned")
    assert dm.take()["session_id"] == base


def test_late_media_rejection_not_hidden_by_session_label(dm):
    dm.send("/session new report")
    dm.send("file please")
    request = dm.take()
    dm.send("/session use 1")
    with patch.object(dm.ch, "_send_file") as send_file:
        dm.ch.send(Reply(ReplyType.FILE, "receipt.pdf"), request)
        assert send_file.call_args.kwargs["caption_sent"] is False
        assert dm.sent[-1][1].startswith("[#2]")


def test_original_task_does_not_follow_the_dm_receiver(dm):
    dm.send("start")
    a = dm.take()
    origin = origin_from_context(a)
    task = dm.tasks.create_task("first", "job", origin=origin, agent_id="default")
    dm.send("/session new receipts")
    dm.send("second")
    b = dm.take()
    runner.deliver_result(dict(task, result="late-first"))
    assert dm.sent[-1][1].startswith("[#1]") and "late-first" in dm.sent[-1][1]
    assert not overview.belongs_to(task, overview.conversation_of(b))
    assert not dm.history.load_messages(b["session_id"])
    assert "late-first" in str(dm.history.load_messages("alice"))


def test_disabled_mode_does_not_expose_named_tasks(dm, monkeypatch):
    dm.send("/session new receipts")
    dm.send("named")
    named = dm.take()
    origin = origin_from_context(named)
    monkeypatch.setitem(conf(), "weixin_dm_sessions", False)
    dm.send("original")
    base = dm.take()
    assert not overview.belongs_to({"origin": origin}, overview.conversation_of(base))
    assert not overview.schedule_visible({"action": {"notify_session_id": named["session_id"]}}, base)
    dm.ch.send(Reply(ReplyType.TEXT, "late"), named)
    assert dm.sent[-1] == ("alice", "[#2] late")


def test_split_text_preserves_origin_and_size(dm, monkeypatch):
    from channel.weixin import weixin_channel

    dm.send("/session new B")
    dm.send("work")
    b = dm.take()
    dm.send("/session use 1")
    monkeypatch.setattr(weixin_channel, "TEXT_CHUNK_LIMIT", 20)
    monkeypatch.setattr(weixin_channel.time, "sleep", lambda _: None)
    dm.sent.clear()
    dm.ch.send(Reply(ReplyType.TEXT, "x" * 36), b)
    assert len(dm.sent) == 3
    assert all(s.startswith("[#2] ") and len(s) <= 20 for _, s in dm.sent)
    assert "".join(s[5:] for _, s in dm.sent) == "x" * 36
