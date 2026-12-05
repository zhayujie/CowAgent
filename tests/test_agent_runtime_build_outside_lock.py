"""Building a runtime must not hold the bridge-wide lock other sessions need."""

import threading
from types import SimpleNamespace

import pytest

from agent.registry import AgentRegistry
from bridge.agent_bridge import AgentBridge

WAIT = 5


class _GatedInitializer:
    """Builds runtimes, optionally pausing inside the build of chosen sessions."""

    def __init__(self, registry):
        self.registry = registry
        self.calls = []
        self.gates = {}      # session_id -> Event the build waits on
        self.entered = {}    # session_id -> Event set once the build started
        self.failures = {}   # session_id -> exception for the next build
        self._lock = threading.Lock()

    def gate(self, session_id):
        self.gates[session_id] = threading.Event()
        self.entered[session_id] = threading.Event()
        return self.gates[session_id]

    def initialize_agent(self, session_id=None, agent_id=None, host_agent_id=None):
        profile = self.registry.get(agent_id)
        with self._lock:
            self.calls.append((profile.id, session_id))
        if session_id in self.entered:
            self.entered[session_id].set()
        if session_id in self.gates:
            assert self.gates[session_id].wait(WAIT), "test gate never opened"
        error = self.failures.pop(session_id, None)
        if error is not None:
            raise error
        return SimpleNamespace(
            agent_id=profile.id,
            workspace_dir=profile.workspace,
            messages=[],
            messages_lock=threading.RLock(),
        )


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    registry = AgentRegistry.from_config(
        {
            "default_agent_id": "primary",
            "agents": [
                {"id": "primary", "name": "Primary", "workspace": str(tmp_path / "primary")},
            ],
        }
    )
    bridge = object.__new__(AgentBridge)
    bridge.agent_registry = registry
    bridge._agent_instances = {}
    bridge._default_agents = {}
    bridge._agents_lock = threading.RLock()
    bridge.agents = {}
    bridge.default_agent = None
    bridge.initializer = _GatedInitializer(registry)
    # Per-session project/prefs lookups are not what these tests are about.
    monkeypatch.setattr(AgentBridge, "_apply_session_project", lambda *a, **k: None)
    monkeypatch.setattr(AgentBridge, "apply_session_prefs", lambda *a, **k: None)
    return bridge


def _in_thread(fn):
    result = {}

    def run():
        try:
            result["value"] = fn()
        except BaseException as e:  # noqa: BLE001 - reported to the test
            result["error"] = e

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


def test_a_slow_build_does_not_block_other_sessions(bridge):
    cached = bridge.get_agent(session_id="old")
    gate = bridge.initializer.gate("new")

    builder, _ = _in_thread(lambda: bridge.get_agent(session_id="new"))
    assert bridge.initializer.entered["new"].wait(WAIT)

    # While "new" is still building, an existing conversation is served...
    other, result = _in_thread(lambda: bridge.get_agent(session_id="old"))
    other.join(WAIT)
    assert not other.is_alive(), "cached session was blocked by another session's build"
    assert result["value"] is cached

    # ...and so is a third, unrelated new conversation.
    third, third_result = _in_thread(lambda: bridge.get_agent(session_id="third"))
    third.join(WAIT)
    assert not third.is_alive()
    assert third_result["value"] is bridge.get_cached_agent("third")

    gate.set()
    builder.join(WAIT)
    assert bridge.get_cached_agent("new") is not None


def test_concurrent_callers_for_one_session_share_one_build(bridge):
    gate = bridge.initializer.gate("s")
    threads = [_in_thread(lambda: bridge.get_agent(session_id="s")) for _ in range(5)]
    assert bridge.initializer.entered["s"].wait(WAIT)
    gate.set()
    for thread, _ in threads:
        thread.join(WAIT)

    agents = {id(result["value"]) for _, result in threads}
    assert len(agents) == 1
    assert bridge.initializer.calls.count(("primary", "s")) == 1
    assert bridge.agents["s"] is bridge.get_cached_agent("s")


def test_clearing_a_session_mid_build_keeps_the_result_out_of_the_cache(bridge):
    gate = bridge.initializer.gate("s")
    builder, result = _in_thread(lambda: bridge.get_agent(session_id="s"))
    assert bridge.initializer.entered["s"].wait(WAIT)

    bridge.clear_session("s")
    gate.set()
    builder.join(WAIT)

    # The caller that built it still gets an agent for its turn, but it is not
    # cached: the next turn rebuilds, as if the clear had come right after.
    assert result["value"] is not None
    assert bridge.get_cached_agent("s") is None
    assert "s" not in bridge.agents
    del bridge.initializer.gates["s"]
    rebuilt = bridge.get_agent(session_id="s")
    assert rebuilt is not result["value"]
    assert bridge.initializer.calls.count(("primary", "s")) == 2


def test_retiring_a_session_mid_build_keeps_the_result_out_of_the_cache(bridge):
    gate = bridge.initializer.gate("s")
    builder, _ = _in_thread(lambda: bridge.get_agent(session_id="s"))
    assert bridge.initializer.entered["s"].wait(WAIT)

    bridge._retire_session_runtimes("s")
    gate.set()
    builder.join(WAIT)

    assert bridge.get_cached_agent("s") is None


def test_a_failed_build_raises_for_its_caller_and_a_waiter_retries(bridge):
    gate = bridge.initializer.gate("s")
    bridge.initializer.failures["s"] = RuntimeError("boom")
    owner, owner_result = _in_thread(lambda: bridge.get_agent(session_id="s"))
    assert bridge.initializer.entered["s"].wait(WAIT)
    waiter, waiter_result = _in_thread(lambda: bridge.get_agent(session_id="s"))

    gate.set()
    owner.join(WAIT)
    waiter.join(WAIT)

    assert isinstance(owner_result.get("error"), RuntimeError)
    assert waiter_result["value"] is bridge.get_cached_agent("s")
    assert not bridge._runtime_builds


def test_default_runtime_build_does_not_block_sessions(bridge):
    cached = bridge.get_agent(session_id="old")
    gate = bridge.initializer.gate(None)
    builder, result = _in_thread(lambda: bridge.get_agent())
    assert bridge.initializer.entered[None].wait(WAIT)

    other, other_result = _in_thread(lambda: bridge.get_agent(session_id="old"))
    other.join(WAIT)
    assert not other.is_alive()
    assert other_result["value"] is cached

    gate.set()
    builder.join(WAIT)
    assert bridge.default_agent is result["value"]
    assert bridge.get_agent() is result["value"]
