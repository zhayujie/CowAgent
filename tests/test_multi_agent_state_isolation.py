import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.memory import (
    MemoryConfig,
    clear_conversation_store_cache,
    get_default_memory_config,
    get_conversation_store,
    register_memory_config,
    reset_memory_configs,
    set_global_memory_config,
)
from common.runtime_identity import identity_scope
from agent.registry import AgentProfile, AgentRegistry, set_agent_registry
from agent.tools.scheduler.integration import (
    get_scheduler_service,
    get_task_store,
    init_scheduler,
    reset_scheduler_services,
)


@pytest.fixture
def isolated_registry(tmp_path, monkeypatch):
    from agent.tools.scheduler.scheduler_service import SchedulerService

    monkeypatch.setattr(
        SchedulerService, "start", lambda service: setattr(service, "running", True)
    )
    monkeypatch.setattr(
        SchedulerService, "stop", lambda service: setattr(service, "running", False)
    )
    registry = AgentRegistry(
        [
            AgentProfile("primary", "Primary", str(tmp_path / "primary")),
            AgentProfile("research", "Research", str(tmp_path / "research")),
        ],
        default_agent_id="primary",
    )
    set_agent_registry(registry)
    clear_conversation_store_cache()
    reset_scheduler_services()
    reset_memory_configs()
    try:
        yield registry
    finally:
        reset_memory_configs()
        reset_scheduler_services()
        clear_conversation_store_cache()
        # ``None``, not the instance from before the test: set_agent_registry
        # pins process-wide, so restoring that instance would leave the
        # registry pinned and outlive this test.
        set_agent_registry(None)


@pytest.fixture
def mcp_workspaces(isolated_registry):
    """Give each Agent an mcp.json naming a server only it should ever boot."""
    import json

    from agent.tools.tool_manager import ToolManager

    for profile in isolated_registry.list(include_disabled=False):
        workspace = Path(profile.workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "mcp.json").write_text(
            json.dumps({"mcpServers": {f"{profile.id}-server": {"command": "true"}}})
        )
    ToolManager.reset_instances()
    try:
        yield isolated_registry
    finally:
        ToolManager.reset_instances()


def _message(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def _task(task_id, name):
    return {
        "id": task_id,
        "name": name,
        "enabled": False,
        "schedule": {"type": "cron", "cron": "0 9 * * *"},
        "action": {"type": "send_message", "content": name},
    }


def test_conversations_with_same_session_id_are_isolated_by_agent_id(
    isolated_registry,
):
    """Two Agents sharing a session_id no longer need separate files: they live
    in the one global file (the default Agent's index.db) and are told apart by
    the agent_id column. The default Agent scopes to "" so its historical rows
    stay valid; every other Agent scopes to its own id."""
    primary = isolated_registry.get("primary")  # the default Agent
    research = isolated_registry.get("research")
    primary_store = get_conversation_store(primary.workspace)
    research_store = get_conversation_store(research.workspace)

    primary_store.append_messages("same-session", [_message("primary")])
    research_store.append_messages("same-session", [_message("research")])

    # Distinct handles, one per Agent...
    assert primary_store is not research_store
    # ...scoped by agent_id: default -> "", others -> their id.
    assert primary_store._agent_id == ""
    assert research_store._agent_id == "research"
    # The same session_id does not collide across Agents.
    assert primary_store.load_messages("same-session")[0]["content"][0]["text"] == "primary"
    assert research_store.load_messages("same-session")[0]["content"][0]["text"] == "research"
    # Both back onto the one global file (the default Agent's index.db).
    global_db = Path(primary.workspace) / "memory/long-term/index.db"
    assert Path(primary_store._db_path) == global_db
    assert Path(research_store._db_path) == global_db


def test_memory_config_keeps_each_agent_index_under_its_workspace(
    isolated_registry,
):
    primary = isolated_registry.get("primary")
    research = isolated_registry.get("research")

    primary_db = MemoryConfig(workspace_root=primary.workspace).get_db_path()
    research_db = MemoryConfig(workspace_root=research.workspace).get_db_path()

    assert primary_db != research_db
    assert primary_db == Path(primary.workspace) / "memory/long-term/index.db"
    assert research_db == Path(research.workspace) / "memory/long-term/index.db"


def test_scheduler_is_one_global_store_tagged_by_agent_id(isolated_registry):
    """Tasks for every Agent live in one file; ownership is a field, not a path.
    Re-binding a channel instance therefore never has to move a task."""
    class Bridge:
        agent_registry = isolated_registry

    bridge = Bridge()
    assert init_scheduler(bridge)

    store = get_task_store()
    primary = _task("daily-p", "Primary daily")
    primary["agent_id"] = "primary"
    research = _task("daily-r", "Research daily")
    research["agent_id"] = "research"
    store.add_task(primary)
    store.add_task(research)

    assert get_task_store(agent_id="primary") is store
    assert get_task_store(agent_id="research") is store
    assert get_scheduler_service(agent_id="primary") is get_scheduler_service(
        agent_id="research"
    )
    assert [t["id"] for t in store.list_tasks(agent_id="primary")] == ["daily-p"]
    assert [t["id"] for t in store.list_tasks(agent_id="research")] == ["daily-r"]
    assert Path(store.store_path) == Path(
        isolated_registry.get("primary").workspace
    ) / "scheduler/tasks.json"


def test_legacy_per_agent_task_files_fold_into_the_global_store(isolated_registry):
    """A one-time boot migration imports each Agent's old tasks.json, stamps
    ``agent_id``, and leaves the source renamed aside — not deleted, so a
    rollback is possible. The default Agent's file *is* the global store, so
    those tasks stay put and only get an owner stamp."""
    import json

    class Bridge:
        agent_registry = isolated_registry

    primary = isolated_registry.get("primary")
    research = isolated_registry.get("research")
    global_path = Path(primary.workspace) / "scheduler" / "tasks.json"
    legacy_path = Path(research.workspace) / "scheduler" / "tasks.json"
    global_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    global_path.write_text(
        json.dumps({"version": 1, "tasks": {"old-p": _task("old-p", "Default leftover")}}),
        encoding="utf-8",
    )
    legacy_path.write_text(
        json.dumps({"version": 1, "tasks": {"old-r": _task("old-r", "Research leftover")}}),
        encoding="utf-8",
    )

    assert init_scheduler(Bridge())
    store = get_task_store()
    assert store.get_task("old-p")["agent_id"] == "primary"
    assert store.get_task("old-r")["agent_id"] == "research"
    assert store.get_task("old-r")["name"] == "Research leftover"
    assert not legacy_path.exists()
    assert legacy_path.with_name("tasks.json.migrated").exists()


def test_list_tasks_treats_missing_agent_id_as_the_default(isolated_registry):
    class Bridge:
        agent_registry = isolated_registry

    assert init_scheduler(Bridge())
    store = get_task_store()
    store.add_task(_task("orphan", "No owner field"))

    assert [t["id"] for t in store.list_tasks(agent_id="primary")] == ["orphan"]
    assert store.list_tasks(agent_id="research") == []


def test_each_agent_boots_only_its_own_mcp_servers(mcp_workspaces, monkeypatch):
    """A process-wide ToolManager let the first Agent to start decide which MCP
    servers existed: everyone else inherited its tools, credentials included,
    and their own servers never booted at all."""
    from agent.tools.tool_manager import ToolManager

    booted = []
    monkeypatch.setattr(
        ToolManager,
        "_load_mcp_tools_async",
        lambda self, configs: booted.append(
            sorted(cfg.get("name") for cfg in configs)
        ),
    )
    # The loader normally runs on a daemon thread; run it inline so the
    # assertion does not race it.
    monkeypatch.setattr(
        "agent.tools.tool_manager.threading.Thread",
        lambda target, args=(), **kwargs: SimpleNamespace(
            start=lambda: target(*args)
        ),
    )

    for agent_id in ("primary", "research"):
        with identity_scope(agent_id=agent_id):
            ToolManager()._load_mcp_tools()

    assert booted == [["primary-server"], ["research-server"]]


def test_tool_manager_instance_is_per_workspace(mcp_workspaces):
    from agent.tools.tool_manager import ToolManager

    with identity_scope(agent_id="primary"):
        primary = ToolManager()
    with identity_scope(agent_id="research"):
        research = ToolManager()
    with identity_scope(agent_id="primary"):
        assert ToolManager() is primary

    assert primary is not research
    assert primary._mcp_json_path() != research._mcp_json_path()
    assert primary._mcp_json_path().endswith(os.path.join("primary", "mcp.json"))
    assert research._mcp_json_path().endswith(os.path.join("research", "mcp.json"))


def test_agents_sharing_one_mcp_json_boot_each_server_once(isolated_registry, monkeypatch):
    """When several Agents resolve to the same shared mcp.json, the same server
    must not be forked once per Agent — they attach to one pooled subprocess."""
    import json

    from agent.tools.tool_manager import ToolManager
    from agent.tools.mcp import mcp_client as mcp_mod
    from agent.tools.mcp.mcp_client import McpClientRegistry

    # Only the default (primary) Agent has an mcp.json; the others share it.
    primary_ws = Path(isolated_registry.get("primary").workspace)
    primary_ws.mkdir(parents=True, exist_ok=True)
    (primary_ws / "mcp.json").write_text(
        json.dumps({"mcpServers": {"shared-server": {"command": "true"}}})
    )

    booted = {"count": 0}

    class _FakeClient:
        def __init__(self, cfg):
            booted["count"] += 1
            self.name = cfg.get("name", "")
            self._proc = SimpleNamespace(poll=lambda: None)

        def initialize(self):
            return True

        def list_tools(self, *, raise_on_error=False):
            return [{"name": f"{self.name}__ping"}]

        def shutdown(self):
            pass

    monkeypatch.setattr(mcp_mod, "McpClient", _FakeClient)
    # Reuse should key on the resolved shared mcp.json, not the Agent workspace.
    monkeypatch.setattr(
        "agent.tools.tool_manager.threading.Thread",
        lambda target, args=(), **kwargs: SimpleNamespace(start=lambda: target(*args)),
    )

    # Fresh process-wide pool for a deterministic count.
    McpClientRegistry()._shared_pool.clear()
    ToolManager.reset_instances()
    try:
        for agent_id in ("primary", "research"):
            with identity_scope(agent_id=agent_id):
                tm = ToolManager()
                tm._load_mcp_tools_async(tm._load_mcp_configs())
        assert booted["count"] == 1
    finally:
        McpClientRegistry()._shared_pool.clear()
        ToolManager.reset_instances()


@pytest.mark.parametrize("reuse", [False, True])
def test_failed_discovery_only_closes_a_new_client(isolated_registry, monkeypatch, reuse):
    from agent.tools.mcp import mcp_client
    from agent.tools.mcp.mcp_client import McpClient, McpClientRegistry
    from agent.tools.tool_manager import ToolManager

    primary_ws = Path(isolated_registry.get("primary").workspace)
    primary_ws.mkdir(parents=True, exist_ok=True)
    (primary_ws / "mcp.json").write_text('{"mcpServers":{"demo":{"command":"demo"}}}')
    monkeypatch.setattr(ToolManager, "_instances", {})
    monkeypatch.setattr(McpClientRegistry, "_instance", None)
    monkeypatch.setattr(mcp_client, "_reload_callback", None)
    monkeypatch.setattr(McpClient, "initialize", lambda self: True)
    closed = []
    monkeypatch.setattr(McpClient, "shutdown", lambda self: closed.append(self))
    registry = McpClientRegistry()

    if reuse:
        with identity_scope(agent_id="primary"):
            first = ToolManager()
            monkeypatch.setattr(McpClient, "_send_request", lambda *args: {"result": {"tools": []}})
            first._load_mcp_tools_async(first._load_mcp_configs())
            assert first.list_mcp_status() == {"demo": "ready"}

    original = registry.get("demo")
    error = {"error": {"code": -32603, "message": "catalog unavailable"}}
    monkeypatch.setattr(McpClient, "_send_request", lambda *args: error)
    with identity_scope(agent_id="research"):
        manager = ToolManager()
        configs = manager._load_mcp_configs()
        manager._load_mcp_tools_async(configs)

    assert manager.list_mcp_status() == {"demo": "failed"}
    key = registry.shared_key(manager._mcp_json_path(), "demo", configs[0])
    assert registry.get_shared_client(key) is registry.get("demo") is original
    assert len(closed) == (0 if reuse else 1)


def test_concurrent_loaders_boot_a_shared_server_once(isolated_registry, monkeypatch):
    """The real regression: each Agent's loader runs on its own thread, so two
    threads can miss the pool for the same server at the same instant. Only one
    must fork the subprocess; the other has to wait and reuse it."""
    import json
    import threading
    import time

    from agent.tools.tool_manager import ToolManager
    from agent.tools.mcp import mcp_client as mcp_mod
    from agent.tools.mcp.mcp_client import McpClientRegistry

    primary_ws = Path(isolated_registry.get("primary").workspace)
    primary_ws.mkdir(parents=True, exist_ok=True)
    (primary_ws / "mcp.json").write_text(
        json.dumps({"mcpServers": {"shared-server": {"command": "true"}}})
    )

    booted = {"count": 0}
    booted_lock = threading.Lock()

    class _FakeClient:
        def __init__(self, cfg):
            with booted_lock:
                booted["count"] += 1
            self.name = cfg.get("name", "")
            self._proc = SimpleNamespace(poll=lambda: None)

        def initialize(self):
            # Simulate a slow fork/handshake to widen the race window.
            time.sleep(0.05)
            return True

        def list_tools(self, *, raise_on_error=False):
            return [{"name": f"{self.name}__ping"}]

        def shutdown(self):
            pass

    monkeypatch.setattr(mcp_mod, "McpClient", _FakeClient)

    McpClientRegistry()._shared_pool.clear()
    McpClientRegistry()._boot_locks.clear()
    ToolManager.reset_instances()

    barrier = threading.Barrier(2)

    def _run(agent_id):
        with identity_scope(agent_id=agent_id):
            tm = ToolManager()
            configs = tm._load_mcp_configs()
        barrier.wait()
        tm._load_mcp_tools_async(configs)

    threads = [threading.Thread(target=_run, args=(a,)) for a in ("primary", "research")]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        assert booted["count"] == 1
    finally:
        McpClientRegistry()._shared_pool.clear()
        McpClientRegistry()._boot_locks.clear()
        ToolManager.reset_instances()


def test_mcp_path_stays_put_when_the_ambient_identity_is_gone(mcp_workspaces):
    """The MCP loader and hot-reload run on threads that carry no identity;
    the instance has to remember which workspace it belongs to."""
    from agent.tools.tool_manager import ToolManager

    with identity_scope(agent_id="research"):
        research = ToolManager()

    assert research._mcp_json_path().endswith(os.path.join("research", "mcp.json"))


def test_registering_one_agents_config_does_not_move_another(isolated_registry):
    """Each Agent's initializer registers its own config. Before this was keyed
    by workspace, the last one to initialize owned where every Agent's memory
    and conversation history landed."""
    for agent_id in ("primary", "research"):
        register_memory_config(
            MemoryConfig(workspace_root=isolated_registry.get(agent_id).workspace)
        )

    for agent_id in ("primary", "research"):
        workspace = Path(isolated_registry.get(agent_id).workspace)
        with identity_scope(agent_id=agent_id):
            assert Path(get_default_memory_config().workspace_root) == workspace
            assert get_conversation_store() is get_conversation_store(str(workspace))


def test_memory_config_follows_routing_without_any_registration(isolated_registry):
    """Startup paths read the config before any Agent has initialized."""
    for agent_id in ("primary", "research"):
        with identity_scope(agent_id=agent_id):
            assert Path(get_default_memory_config().workspace_root) == Path(
                isolated_registry.get(agent_id).workspace
            )


def test_pinned_config_overrides_routing(isolated_registry):
    pinned = MemoryConfig(workspace_root=isolated_registry.get("primary").workspace)
    try:
        set_global_memory_config(pinned)
        with identity_scope(agent_id="research"):
            assert get_default_memory_config() is pinned
    finally:
        set_global_memory_config(None)
    with identity_scope(agent_id="research"):
        assert get_default_memory_config() is not pinned


def test_no_argument_conversation_store_preserves_single_agent_default(
    isolated_registry,
):
    previous = get_default_memory_config()
    default_workspace = isolated_registry.get("primary").workspace
    try:
        set_global_memory_config(MemoryConfig(workspace_root=default_workspace))
        clear_conversation_store_cache()
        default_store = get_conversation_store()
        explicit_store = get_conversation_store(default_workspace)
        assert default_store is explicit_store
    finally:
        set_global_memory_config(previous)
        clear_conversation_store_cache()
