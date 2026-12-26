"""Conversation commands must use the same Agent and session as chat."""
import os
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import plugins
from agent.memory.conversation_store import ConversationStore
from agent.registry import AgentProfile, AgentRegistry
from agent.routing import AgentRouter
from bridge.agent_bridge import AgentBridge
from bridge.bridge import Bridge
from bridge.context import Context, ContextType
from plugins import Event, EventContext

_old_plugin_path = plugins.instance.current_plugin_path
plugins.instance.current_plugin_path = os.path.join(os.getcwd(), "plugins", "cow_cli")
try:
    from plugins.cow_cli.cow_cli import CowCliPlugin
finally:
    plugins.instance.current_plugin_path = _old_plugin_path


@pytest.fixture
def stores(tmp_path):
    stores = {key: ConversationStore(tmp_path / "history.db", agent_id=key) for key in ("main", "second")}
    for key, store in stores.items():
        store.append_messages("shared", [{"role": "user", "content": key}])
    return stores


@pytest.fixture
def runtimes(monkeypatch, tmp_path, stores):
    bridge = AgentBridge.__new__(AgentBridge)
    bridge.agent_registry = AgentRegistry([
        AgentProfile(key, key, str(tmp_path / key)) for key in ("main", "second")
    ], "main")
    bridge.agent_router = AgentRouter(bridge.agent_registry)
    bridge._agents_lock = RLock()
    bridge._maybe_evict_idle_runtimes = bridge._touch_runtime = Mock()
    bridge._apply_session_project = bridge.apply_session_prefs = Mock()
    agents = {
        key: SimpleNamespace(
            messages_lock=RLock(),
            messages=[{"role": "user", "content": key}] * count,
            compact_context=Mock(return_value={"ok": True}),
        )
        for count, key in enumerate(("main", "second"), 1)
    }
    bridge._agent_instances = {(key, "shared"): agent for key, agent in agents.items()}
    bridge.get_conversation_store = lambda agent_id=None: stores[agent_id or "main"]
    monkeypatch.setattr(Bridge(), "_agent_bridge", bridge)
    return agents


def run_command(command, route):
    cli = CowCliPlugin()
    if route is None:
        return cli.execute(command, session_id="shared")
    context = Context(ContextType.TEXT, command, {"session_id": "shared", **route})
    event = EventContext(Event.ON_HANDLE_CONTEXT, {"channel": None, "context": context})
    cli.on_handle_context(event)
    return event["reply"].content


@pytest.mark.parametrize("route,target", [
    ({"agent_id": "second", "bound_agent_id": "main"}, "second"),
    ({"bound_agent_id": "second"}, "second"),
    ({"agent_id": "main"}, "main"),
    ({}, "main"),
    (None, "main"),
])
def test_conversation_commands_share_the_chat_route(runtimes, route, target):
    current = runtimes[target]
    other = runtimes["main" if target == "second" else "second"]
    untouched = other.messages.copy()
    count = len(current.messages)

    info = run_command("/context", route)
    assert f"Total messages: {count}" in info or f"总消息数: {count}" in info

    run_command("/compact", route)
    current.compact_context.assert_called_once_with()
    other.compact_context.assert_not_called()

    reply = run_command("/clear", route)
    assert f"({count} messages)" in reply or f"({count} 条消息)" in reply
    assert current.messages == []
    assert other.messages == untouched


def test_context_clear_alias_uses_the_bound_agent(runtimes):
    run_command("/context clear", {"bound_agent_id": "second"})
    assert runtimes["second"].messages == []
    assert len(runtimes["main"].messages) == 1


def test_invalid_explicit_route_does_not_clear_default(runtimes):
    run_command("/clear", {"agent_id": "missing"})
    assert len(runtimes["main"].messages) == 1


@pytest.mark.parametrize("command", ["/clear", "/context clear"])
@pytest.mark.parametrize("route,target", [
    ({"agent_id": "second"}, "second"),
    ({}, "main"),
    (None, "main"),
])
def test_a_cleared_conversation_is_not_restored(runtimes, stores, command, route, target):
    # What a runtime rebuilt after a restart would load.
    other = "main" if target == "second" else "second"
    untouched = stores[other].load_messages("shared")
    run_command(command, route)
    assert stores[target].load_messages("shared") == []
    assert stores[other].load_messages("shared") == untouched

    later = [{"role": "user", "content": "a new topic"}]
    stores[target].append_messages("shared", later)
    assert stores[target].load_messages("shared") == later
