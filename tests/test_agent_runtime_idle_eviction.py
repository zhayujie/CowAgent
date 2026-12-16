"""Idle session runtimes are released instead of living for the whole process."""

import threading
from types import SimpleNamespace

import pytest

import bridge.agent_bridge as agent_bridge_module
from agent.protocol import get_cancel_registry
from agent.registry import AgentRegistry
from bridge.agent_bridge import AgentBridge


class _FakeInitializer:
    def __init__(self, registry):
        self.registry = registry
        self.calls = []

    def initialize_agent(self, session_id=None, agent_id=None, host_agent_id=None):
        profile = self.registry.get(agent_id)
        self.calls.append((profile.id, session_id))
        return SimpleNamespace(
            agent_id=profile.id,
            workspace_dir=profile.workspace,
            messages=[],
            messages_lock=threading.RLock(),
        )


def _bridge(tmp_path):
    registry = AgentRegistry.from_config(
        {
            "default_agent_id": "primary",
            "agents": [
                {"id": "primary", "name": "Primary", "workspace": str(tmp_path / "primary")},
                {"id": "research", "name": "Research", "workspace": str(tmp_path / "research")},
            ],
        }
    )
    # Built like the other runtime tests: without __init__, so the eviction
    # state must also work when it was never set up there.
    bridge = object.__new__(AgentBridge)
    bridge.agent_registry = registry
    bridge._agent_instances = {}
    bridge._default_agents = {}
    bridge._agents_lock = threading.RLock()
    bridge.agents = {}
    bridge.default_agent = None
    bridge.initializer = _FakeInitializer(registry)
    return bridge


@pytest.fixture
def clock(monkeypatch):
    # Only the bridge's clock: the global time.time keeps running for logging
    # and the cancel registry.
    now = {"t": 1_000_000.0}
    monkeypatch.setattr(
        agent_bridge_module, "time", SimpleNamespace(time=lambda: now["t"])
    )
    return now


@pytest.fixture
def settings(monkeypatch):
    cfg = {"agent_session_idle_hours": 1}
    monkeypatch.setattr(agent_bridge_module, "conf", lambda: cfg)
    evolution = SimpleNamespace(enabled=False, idle_seconds=600)
    monkeypatch.setattr(
        "agent.evolution.config.get_evolution_config", lambda: evolution
    )
    return SimpleNamespace(cfg=cfg, evolution=evolution)


def test_idle_runtime_is_evicted_and_rebuilt(tmp_path, clock):
    bridge = _bridge(tmp_path)
    old = bridge.get_agent(session_id="idle")
    clock["t"] += 3600
    fresh = bridge.get_agent(session_id="fresh")

    assert bridge.evict_idle_runtimes(1800) == 1
    assert bridge.get_cached_agent("idle") is None
    assert "idle" not in bridge.agents
    assert bridge.get_cached_agent("fresh") is fresh

    rebuilt = bridge.get_agent(session_id="idle")
    assert rebuilt is not old
    assert bridge.initializer.calls.count(("primary", "idle")) == 2


def test_runtime_in_a_run_is_kept(tmp_path, clock):
    bridge = _bridge(tmp_path)
    agent = bridge.get_agent(session_id="busy")
    agent._evo_run_active = True
    clock["t"] += 3600

    assert bridge.evict_idle_runtimes(1800) == 0
    assert bridge.get_cached_agent("busy") is agent


def test_runtime_with_a_live_cancel_token_is_kept(tmp_path, clock):
    bridge = _bridge(tmp_path)
    agent = bridge.get_agent(session_id="chat", agent_id="research")
    clock["t"] += 3600
    registry = get_cancel_registry()
    # Non-default agents namespace the session id, as agent_reply does.
    registry.register("req-eviction-test", session_id="research::chat")
    try:
        assert bridge.evict_idle_runtimes(1800) == 0
        assert bridge.get_cached_agent("chat", agent_id="research") is agent
    finally:
        registry.unregister("req-eviction-test")
    assert bridge.evict_idle_runtimes(1800) == 1


def test_default_runtimes_are_never_evicted(tmp_path, clock):
    bridge = _bridge(tmp_path)
    default = bridge.get_agent()
    clock["t"] += 10 * 86400

    assert bridge.evict_idle_runtimes(1) == 0
    assert bridge.get_agent() is default
    assert bridge.default_agent is default


def test_get_agent_sweeps_at_most_once_per_interval(tmp_path, clock, settings):
    bridge = _bridge(tmp_path)
    bridge.get_agent(session_id="a")  # first call sweeps (nothing to evict)
    clock["t"] += 2 * 3600
    bridge.get_agent(session_id="b")  # sweeps: "a" idle for 2h > 1h TTL
    assert bridge.get_cached_agent("a") is None

    bridge.get_agent(session_id="a")
    clock["t"] += 2 * 3600
    bridge._next_runtime_sweep = clock["t"] + 60  # a sweep is not due yet
    bridge.get_agent(session_id="c")
    assert bridge.get_cached_agent("a") is not None
    assert bridge.get_cached_agent("b") is not None


def test_requested_runtime_is_not_evicted_by_its_own_sweep(tmp_path, clock, settings):
    bridge = _bridge(tmp_path)
    agent = bridge.get_agent(session_id="returning")
    clock["t"] += 5 * 3600

    assert bridge.get_agent(session_id="returning") is agent
    assert bridge.initializer.calls == [("primary", "returning")]


def test_zero_hours_disables_eviction(tmp_path, clock, settings):
    settings.cfg["agent_session_idle_hours"] = 0
    bridge = _bridge(tmp_path)
    bridge.get_agent(session_id="a")
    clock["t"] += 30 * 86400
    bridge.get_agent(session_id="b")

    assert bridge.get_cached_agent("a") is not None


def test_eviction_is_off_by_default(tmp_path, clock, settings):
    from config import available_setting

    assert available_setting["agent_session_idle_hours"] == 0
    del settings.cfg["agent_session_idle_hours"]
    bridge = _bridge(tmp_path)
    bridge.get_agent(session_id="a")
    clock["t"] += 30 * 86400
    bridge.get_agent(session_id="b")

    assert bridge.get_cached_agent("a") is not None


def test_invalid_setting_falls_back_to_disabled(settings):
    settings.cfg["agent_session_idle_hours"] = "soon"
    assert AgentBridge._runtime_idle_ttl_seconds() == 0


def test_ttl_never_undercuts_the_self_evolution_window(settings):
    settings.cfg["agent_session_idle_hours"] = 0.01  # 36 seconds
    settings.evolution.enabled = True
    settings.evolution.idle_seconds = 1200

    ttl = AgentBridge._runtime_idle_ttl_seconds()

    assert ttl == 1200 + agent_bridge_module._EVOLUTION_SCAN_MARGIN_SECONDS


def test_timestamps_of_cleared_sessions_are_forgotten(tmp_path, clock):
    bridge = _bridge(tmp_path)
    bridge.get_agent(session_id="gone")
    bridge.clear_session("gone")

    bridge.evict_idle_runtimes(1800)

    assert ("primary", "gone") not in bridge._runtime_last_used
