import threading
import time
from types import SimpleNamespace

import pytest

from agent.protocol import get_cancel_registry
from agent.registry import AgentProfile, AgentRegistry
from agent.tools.agent_delegate.agent_delegate import (
    AgentDelegateTool,
    DelegationPolicy,
    _local_run_deadline,
    attach_agent_delegate_to_tool,
)
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType


def _registry(disable_research=False):
    return AgentRegistry(
        [
            AgentProfile("primary", "Primary", "/tmp/delegate-primary"),
            AgentProfile(
                "research",
                "Research",
                "/tmp/delegate-research",
                enabled=not disable_research,
            ),
        ],
        "primary",
    )


def _context(agent_id="primary", session_id="user-session", **values):
    context = Context(ContextType.TEXT, "source turn", kwargs={})
    context["agent_id"] = agent_id
    context["session_id"] = session_id
    for key, value in values.items():
        context[key] = value
    return context


@pytest.fixture(autouse=True)
def _team_members(monkeypatch):
    """Make every conversation a team of primary + research by default.

    Targets are bounded to the conversation's members, read from session_prefs.
    Rather than touch the real store, stub the read so tests declare the roster
    inline; individual tests override ``roster`` to model a solo conversation.
    """
    roster = {"members": ["primary", "research"]}

    def fake_get_prefs(session_id, agent_id=None):
        return dict(roster)

    from agent.workspace import session_prefs

    monkeypatch.setattr(session_prefs, "get_prefs", fake_get_prefs)
    return roster


class FakeBridge:
    def __init__(self, registry=None):
        self.agent_registry = registry or _registry()
        self.calls = []

    @staticmethod
    def _cancel_key(agent_id, token, default_agent_id):
        return token if agent_id == default_agent_id else f"{agent_id}::{token}"

    def agent_reply(self, query, context=None, on_event=None):
        self.calls.append((query, context, on_event))
        return Reply(ReplyType.TEXT, "delegated result")


def _tool(bridge=None, config=None, context=None):
    tool = AgentDelegateTool(config=config)
    attach_agent_delegate_to_tool(
        tool,
        bridge or FakeBridge(),
        context or _context(),
    )
    return tool


def test_policy_defaults_to_other_agents_and_honors_allowlist():
    default = DelegationPolicy.from_config({})
    assert default.allows("primary", "research") is True
    assert default.allows("primary", "primary") is False

    restricted = DelegationPolicy.from_config(
        {"allowed_targets": {"primary": ["research"], "research": []}}
    )
    assert restricted.allows("primary", "research") is True
    assert restricted.allows("research", "primary") is False


def test_policy_timeout_defaults_to_ten_minutes():
    assert DelegationPolicy.from_config({}).timeout_seconds == 600.0


def test_delegate_runs_target_with_source_attribution_and_private_relay_session():
    bridge = FakeBridge()
    tool = _tool(bridge=bridge)

    result = tool.execute({"agent_id": "research", "task": "Check the evidence"})

    assert result.status == "success"
    assert result.result["agent_id"] == "research"
    assert result.result["delegated_by"] == "primary"
    assert result.result["status"] == "done"
    assert result.result["content"] == "delegated result"
    query, context, on_event = bridge.calls[0]
    assert "Delegated by Agent 'Primary' (primary)" in query
    assert context.get("agent_id") == "research"
    assert context.get("channel_type") == "agent"
    assert context.get("is_delegated_task") is True
    assert context.get("delegation_trace") == ["primary", "research"]
    assert context.get("session_id").startswith("delegate_primary_research_")
    # The teammate's run is now watched so its steps can be shown live.
    assert callable(on_event)
    # A human-readable summary rides alongside the JSON the model reads.
    assert result.display is not None
    assert "Primary → Research" in result.display
    assert "delegated result" in result.display


def test_delegate_keeps_the_answer_when_the_teammate_sent_a_file():
    class FileBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            reply = Reply(ReplyType.IMAGE_URL, "https://example.com/chart.png")
            reply.text_content = "Refund rate doubled to 2.63%."
            return reply

    result = _tool(bridge=FileBridge()).execute({"agent_id": "research", "task": "Check"})

    content = result.result["content"]
    assert content.startswith("Refund rate doubled to 2.63%.")
    assert "![](https://example.com/chart.png)" in content


def test_delegate_leaves_an_unpublished_file_as_a_plain_path():
    class LocalFileBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            return Reply(ReplyType.IMAGE_URL, "file:///tmp/chart.png")

    result = _tool(bridge=LocalFileBridge()).execute({"agent_id": "research", "task": "Check"})

    assert result.result["content"] == "file:///tmp/chart.png"


def test_delegate_rejects_targets_outside_the_conversation_and_lists_the_real_ones(
    _team_members,
):
    _team_members["members"] = ["primary"]  # research is not a teammate here
    tool = _tool()

    result = tool.execute({"agent_id": "research", "task": "Do work"})

    assert result.status == "error"
    assert "is not a teammate you can delegate to" in result.result
    # The error names the actual options so the model can correct itself. Here
    # only the source is a member, so there is no one to delegate to.
    assert "no teammates you can delegate to" in result.result


def test_delegate_error_names_the_available_teammates(_team_members):
    _team_members["members"] = ["research"]
    tool = _tool()

    result = tool.execute({"agent_id": "missing", "task": "Do work"})

    assert result.status == "error"
    assert "is not a teammate you can delegate to" in result.result
    # The hint names ids plainly, without the "@" the roster shows.
    assert "Research (research)" in result.result
    assert "@research" not in result.result


def test_delegate_accepts_an_agent_id_with_a_leading_at_sign():
    """The roster shows ids as "@id", so a model often passes the "@" too."""
    bridge = FakeBridge()
    tool = _tool(bridge=bridge)

    result = tool.execute({"agent_id": "@research", "task": "Check it"})

    assert result.status == "success"
    assert result.result["agent_id"] == "research"


def test_delegate_passes_the_team_roster_down_the_chain(_team_members):
    """The delegated turn carries the team so it can hand work onward.

    Its private session has no roster of its own, so the source seeds the
    downstream context with the whole team, minus whoever is already in the
    chain — the cycle guard, not the roster, stops loops. Here primary hands
    to research; designer stays reachable for research's own next hop, while
    primary (now in the chain) drops out.
    """
    registry = AgentRegistry(
        [
            AgentProfile("primary", "Primary", "/tmp/delegate-primary"),
            AgentProfile("research", "Research", "/tmp/delegate-research"),
            AgentProfile("designer", "Designer", "/tmp/delegate-designer"),
        ],
        "primary",
    )
    _team_members["members"] = ["research", "designer"]
    bridge = FakeBridge(registry=registry)
    tool = _tool(bridge=bridge)

    tool.execute({"agent_id": "research", "task": "Look into it"})

    _, context, _ = bridge.calls[0]
    # designer is still reachable; primary is in the chain and drops out.
    # research (the downstream itself) is filtered when it resolves its roster.
    assert context.get("delegation_members") == ["designer", "research"]


def test_delegate_reads_the_inherited_roster_when_the_session_has_none(_team_members):
    """A downstream hop resolves teammates from the inherited roster.

    On a delegated turn session_prefs holds no members for the source's private
    session; the team travels in ``delegation_members`` instead, and that is
    what bounds who the source may reach.
    """
    registry = AgentRegistry(
        [
            AgentProfile("primary", "Primary", "/tmp/delegate-primary"),
            AgentProfile("research", "Research", "/tmp/delegate-research"),
            AgentProfile("designer", "Designer", "/tmp/delegate-designer"),
        ],
        "primary",
    )
    bridge = FakeBridge(registry=registry)
    _team_members["members"] = ["research", "designer"]
    first = _tool(bridge=bridge).execute({"agent_id": "research", "task": "Plan the work"})
    assert first.status == "success"
    _, context, _ = bridge.calls[0]

    # The private session has no roster, so the next hop uses the inherited one.
    _team_members["members"] = []
    tool = _tool(bridge=bridge, context=context)

    ok = tool.execute({"agent_id": "designer", "task": "Make a banner"})
    assert ok.status == "success"
    assert ok.result["agent_id"] == "designer"
    _, delegated_context, _ = bridge.calls[-1]
    assert delegated_context.get("delegated_project_origin") == ("user-session", "primary")

    # primary is in the trace, so the cycle guard refuses it even though it is
    # an inherited teammate.
    looped = tool.execute({"agent_id": "primary", "task": "Loop back"})
    assert looped.status == "error"


def test_guest_speaker_delegates_under_its_own_identity_and_can_reach_the_host(
    _team_members,
):
    """A guest answering the turn delegates as itself and may hand work to the host.

    The user addressed a teammate by name, so the guest (``speaker_agent_id``)
    speaks while routing has overwritten ``agent_id`` with the conversation
    host. Delegation must run under the guest's identity — not the host's — and
    the host must be a reachable teammate, mirroring the prompt roster
    ``[host, *members]``. Without this the guest hands work to the host and the
    tool rejects it as "not a teammate" (the reported bug).
    """
    bridge = FakeBridge()
    # research is the guest speaking; primary is the host (owner) it answers for.
    _team_members["members"] = ["research"]
    context = _context(agent_id="primary", speaker_agent_id="research")
    tool = _tool(bridge=bridge, context=context)

    result = tool.execute({"agent_id": "primary", "task": "Please cover the intro"})

    assert result.status == "success"
    assert result.result["agent_id"] == "primary"
    # Attribution is the guest, not the host whose conversation this is.
    assert result.result["delegated_by"] == "research"
    query, delegated_context, _ = bridge.calls[0]
    assert "Delegated by Agent 'Research' (research)" in query
    assert delegated_context.get("delegation_trace") == ["research", "primary"]
    assert delegated_context.get("delegated_project_origin") == ("user-session", "primary")


@pytest.mark.parametrize("route", ["owner", "guest", "nested"])
def test_external_delegation_uses_the_conversation_project(
    _team_members, tmp_path, monkeypatch, route
):
    import sys
    from pathlib import Path

    from agent.external.spec import load_specs
    from agent.external.transport import ExternalAgentTransport
    from agent.multiagent import add_transport, remove_transport
    from agent.workspace import project_store

    monkeypatch.setattr(project_store, "_store_file", lambda: str(tmp_path / "projects.json"))
    monkeypatch.setattr("agent.security.sandbox.wrap", lambda *a, **k: None)
    project = tmp_path / "project"
    project.mkdir()
    project_store.set_project_dir("user-session", str(project), "primary")
    workspace = tmp_path / "workspace"
    engine = {
        "id": "editor",
        "command": [sys.executable, str(Path(__file__).with_name("acp_fake_agent.py"))],
        "workspace": str(workspace),
        "share_assets": False,
    }
    transport = ExternalAgentTransport(loader=lambda: load_specs([engine]))
    _team_members["members"] = ["research", "editor"]
    add_transport("test-editor", transport)
    try:
        bridge = FakeBridge()
        if route == "nested":
            first = _tool(bridge=bridge).execute({"agent_id": "research", "task": "Plan the work"})
            assert first.status == "success"
            context = bridge.calls[0][1]
        elif route == "guest":
            context = _context(speaker_agent_id="research")
        else:
            context = _context()
        tool = _tool(bridge=bridge, context=context)
        result = tool.execute({"agent_id": "editor", "task": "EDIT page.html"})
        assert result.status == "success"
        assert result.result["delegated_by"] == ("primary" if route == "owner" else "research")
        assert (project / "page.html").read_text() == "edited"
        assert not (workspace / "page.html").exists()

        # Clearing the owner's selection must also retire the old engine cwd.
        project_store.set_project_dir("user-session", None, "primary")
        result = tool.execute({"agent_id": "editor", "task": "EDIT next.html"})
        assert result.status == "success"
        assert (workspace / "next.html").read_text() == "edited"
        assert not (project / "next.html").exists()
    finally:
        remove_transport("test-editor")
        transport.pool.close_all()


def test_guest_speaker_cannot_delegate_to_itself(_team_members):
    """The guest may reach the host and other members, but never itself."""
    _team_members["members"] = ["research"]
    context = _context(agent_id="primary", speaker_agent_id="research")
    tool = _tool(context=context)

    result = tool.execute({"agent_id": "research", "task": "Do it yourself"})

    assert result.status == "error"
    assert "is not a teammate you can delegate to" in result.result
    # The host is offered as a real option; the guest itself is not.
    assert "Primary (primary)" in result.result


def test_delegate_rejects_unknown_targets_as_non_teammates():
    tool = _tool()
    result = tool.execute({"agent_id": "missing", "task": "Do work"})
    assert result.status == "error"
    # Unknown ids are simply not teammates; the roster is offered instead.
    assert "is not a teammate you can delegate to" in result.result


def test_delegate_honors_the_allowlist_by_hiding_disallowed_teammates():
    # research is a member, but the ACL forbids primary -> research, so it is
    # not offered and delegating to it is refused as a non-teammate.
    denied = _tool(config={"allowed_targets": {"primary": []}})
    result = denied.execute({"agent_id": "research", "task": "Do work"})
    assert result.status == "error"
    assert "is not a teammate you can delegate to" in result.result


def test_delegate_rejects_cycles_and_depth_overflow():
    cycle = _tool(
        context=_context(
            agent_id="research",
            delegation_trace=["primary", "research"],
            delegation_depth=1,
        )
    )
    result = cycle.execute({"agent_id": "primary", "task": "Send it back"})
    assert result.status == "error"
    assert "cycle rejected" in result.result

    too_deep = _tool(
        config={"max_depth": 1},
        context=_context(delegation_trace=["primary"], delegation_depth=1),
    )
    result = too_deep.execute({"agent_id": "research", "task": "Go deeper"})
    assert result.status == "error"
    assert "exceeds the maximum" in result.result


def test_delegate_enforces_message_limit():
    tool = _tool(config={"max_message_chars": 4})
    result = tool.execute({"agent_id": "research", "task": "12345"})
    assert result.status == "error"
    assert "exceeds 4 characters" in result.result


def test_delegate_reports_a_target_failure_through_the_result():
    class FailingBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            return Reply(ReplyType.ERROR, "target exploded")

    tool = _tool(bridge=FailingBridge())

    result = tool.execute({"agent_id": "research", "task": "Do work"})

    assert result.status == "error"
    assert "target exploded" in result.result
    # Failures are shown to the watcher too, not just returned to the model.
    assert result.display is not None
    assert "Primary → Research" in result.display
    assert "target exploded" in result.display


def test_delegate_relays_the_teammates_turn_bracketed_by_who_is_speaking():
    """The teammate's turn surfaces live, attributed, in its own right."""

    class ToolingBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            on_event({"type": "reasoning_update", "data": {"delta": "let me look"}})
            on_event(
                {
                    "type": "tool_execution_start",
                    "data": {"tool_name": "web_search", "arguments": {"q": "x"},
                             "tool_call_id": "t1"},
                }
            )
            on_event(
                {
                    "type": "tool_execution_end",
                    "data": {"tool_name": "web_search", "status": "success",
                             "tool_call_id": "t1", "execution_time": 0.5},
                }
            )
            on_event({"type": "message_update", "data": {"delta": "found it"}})
            # Bookkeeping the watcher has no use for stays behind.
            on_event({"type": "turn_end", "data": {}})
            return Reply(ReplyType.TEXT, "found it")

    emitted = []
    tool = _tool(bridge=ToolingBridge())
    tool.tool_call_id = "card-123"
    tool.event_callback = lambda etype, data: emitted.append((etype, data))

    result = tool.execute({"agent_id": "research", "task": "Look it up"})

    assert result.status == "success"
    # The turn is bracketed, so a client knows whose reply the middle is.
    assert [etype for etype, _ in emitted] == [
        "peer_message_start",
        "reasoning_update",
        "tool_execution_start",
        "tool_execution_end",
        "message_update",
        "peer_message_end",
    ]
    opening = emitted[0][1]
    assert opening["agent_id"] == "research"
    assert opening["card_id"] == "card-123"
    assert opening["source_id"] == "primary"
    assert emitted[-1][1]["agent_id"] == "research"


def test_delegate_closes_the_teammates_turn_when_the_hand_off_fails():
    """A teammate that dies mid-sentence still gives the floor back."""

    class ExplodingBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            on_event({"type": "message_update", "data": {"delta": "starting"}})
            raise RuntimeError("target exploded")

    emitted = []
    tool = _tool(bridge=ExplodingBridge())
    tool.event_callback = lambda etype, data: emitted.append((etype, data))

    result = tool.execute({"agent_id": "research", "task": "Look it up"})

    assert result.status == "error"
    types = [etype for etype, _ in emitted]
    assert types[0] == "peer_message_start"
    assert types[-1] == "peer_message_end"


@pytest.mark.parametrize("outcome", ["failed", "exception", "done"])
def test_peer_turn_ends_with_the_delegation_outcome(_team_members, outcome):
    from agent.multiagent import InvokeResult, PeerTransport, add_transport, remove_transport

    class Remote(PeerTransport):
        def invoke(self, request, on_event=None):
            on_event({"type": "message_update", "data": {"delta": "working"}})
            if outcome == "exception":
                raise RuntimeError("disconnected")
            if outcome == "failed":
                return InvokeResult.failed("exceeded the time budget")
            return InvokeResult(status="done", content="finished")

    remote = Remote()
    remote.register_peers([{"id": "remote"}])
    _team_members["members"] = ["remote"]
    emitted = []
    tool = _tool()
    tool.event_callback = lambda kind, data: emitted.append((kind, data))
    add_transport("test-peer-outcome", remote)
    try:
        result = tool.execute({"agent_id": "remote", "task": "Look it up"})
    finally:
        remove_transport("test-peer-outcome")

    assert result.status == ("success" if outcome == "done" else "error")
    ends = [data["status"] for kind, data in emitted if kind == "peer_message_end"]
    assert ends == ["done" if outcome == "done" else "failed"]


def test_delegate_passes_a_nested_hand_off_straight_through():
    """A teammate delegating onward reads as another turn, not a nested one."""

    class ForwardingBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            on_event({"type": "message_update", "data": {"delta": "asking someone"}})
            # What the teammate's own delegation emitted, seen from up here.
            on_event({"type": "peer_message_start", "data": {"agent_id": "writer"}})
            on_event({"type": "message_update", "data": {"delta": "drafted"}})
            on_event({"type": "peer_message_end", "data": {"agent_id": "writer"}})
            return Reply(ReplyType.TEXT, "done")

    emitted = []
    tool = _tool(bridge=ForwardingBridge())
    tool.event_callback = lambda etype, data: emitted.append((etype, data))

    tool.execute({"agent_id": "research", "task": "Look it up"})

    # Flat: research opens, writer opens and closes inside it, research closes.
    assert [etype for etype, _ in emitted] == [
        "peer_message_start",
        "message_update",
        "peer_message_start",
        "message_update",
        "peer_message_end",
        "peer_message_end",
    ]
    assert emitted[2][1]["agent_id"] == "writer"


def test_delegate_says_nothing_when_the_teammate_never_speaks():
    """No turn, no brackets: a silent hand-off leaves no empty bubble behind."""

    class SilentBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            on_event({"type": "turn_start", "data": {}})
            return Reply(ReplyType.TEXT, "")

    emitted = []
    tool = _tool(bridge=SilentBridge())
    tool.event_callback = lambda etype, data: emitted.append((etype, data))

    tool.execute({"agent_id": "research", "task": "Look it up"})

    assert emitted == []


def test_delegate_serializes_hands_off_to_the_same_target_session():
    """A second delegation to the same relay session waits for the first."""

    order = []
    gate = threading.Event()

    class SlowBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            order.append(("start", query))
            gate.wait(1)
            order.append(("end", query))
            return Reply(ReplyType.TEXT, "ok")

    bridge = SlowBridge()

    def run_first():
        _tool(bridge=bridge).execute({"agent_id": "research", "task": "first"})

    first = threading.Thread(target=run_first)
    first.start()
    # Let the first delegation acquire the relay lock and start.
    deadline = time.monotonic() + 1
    while not order and time.monotonic() < deadline:
        time.sleep(0.01)

    second_done = threading.Event()

    def run_second():
        _tool(bridge=bridge).execute({"agent_id": "research", "task": "second"})
        second_done.set()

    second = threading.Thread(target=run_second)
    second.start()

    # The second must not have finished while the first still holds the lock.
    assert not second_done.wait(0.2)
    gate.set()
    first.join(2)
    second.join(2)
    assert order[0] == ("start", _query_for("first", order))
    assert order.index(("end", _query_for("first", order))) < order.index(
        ("start", _query_for("second", order))
    )


def test_parent_stop_leaves_a_busy_relay_without_waiting_for_its_owner(monkeypatch):
    import agent.tools.agent_delegate.agent_delegate as delegate

    busy = threading.Lock()
    waiting = threading.Event()

    def acquire(timeout):
        waiting.set()
        return busy.acquire(timeout=timeout)

    lock = SimpleNamespace(acquire=acquire, release=busy.release)
    monkeypatch.setattr(delegate, "_relay_lock", lambda session_id: lock)
    bridge = FakeBridge()
    tool = _tool(bridge, {"timeout_seconds": 5})
    tool.cancel_event = threading.Event()
    args = {"agent_id": "research", "task": "queued"}
    results = []
    waiter = threading.Thread(target=lambda: results.append(tool.execute(args)))
    try:
        with busy:
            waiter.start()
            assert waiting.wait(2)
            tool.cancel_event.set()
            waiter.join(1)
            assert not waiter.is_alive()
            assert results[0].status == "error"
            assert "cancel" in results[0].result.lower()
            assert busy.locked()
            assert not bridge.calls
    finally:
        waiter.join(2)
    assert _tool(bridge).execute(args).status == "success"


@pytest.mark.parametrize("waited", [4.95, 5.0])
def test_waiting_for_a_teammate_counts_toward_the_local_budget(monkeypatch, waited):
    import agent.tools.agent_delegate.agent_delegate as delegate

    # Model the time spent queued without making the test wait five seconds.
    now = 100.0
    held = threading.Lock()

    def acquire(timeout):
        nonlocal now
        now += waited
        return held.acquire(timeout=timeout)

    lock = SimpleNamespace(acquire=acquire, release=held.release)
    monkeypatch.setattr(delegate, "_relay_lock", lambda session_id: lock)
    monkeypatch.setattr(delegate, "time", SimpleNamespace(monotonic=lambda: now))

    class WaitingBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            self.calls.append(query)
            event = get_cancel_registry().get_event(f"research::{context['request_id']}")
            event.wait(1)
            return Reply(ReplyType.TEXT, "late answer")

    bridge = WaitingBridge()
    result = _tool(bridge, {"timeout_seconds": 5}).execute({"agent_id": "research", "task": "queued"})
    assert result.status == "error"
    assert ("time budget" if waited < 5 else "timed out waiting") in result.result
    assert len(bridge.calls) == (1 if waited < 5 else 0)
    assert not held.locked()


def _query_for(task, order):
    for kind, query in order:
        if task in query:
            return query
    raise AssertionError(f"no query recorded for {task}")


# A delegated run inherits the delegating conversation's permission mode.


class _Source:
    def __init__(self, mode="read-only"):
        self._mode = mode

    def effective_permission_mode(self):
        return self._mode


_DEFAULT = object()


class PeekBridge(FakeBridge):
    """``source=None`` means no live source instance, as for a nested hop."""

    def __init__(self, registry=None, source_mode="read-only", source=_DEFAULT):
        super().__init__(registry)
        self._source = _Source(source_mode) if source is _DEFAULT else source
        self.peeked = []

    def peek_agent(self, session_id, agent_id=None):
        self.peeked.append((session_id, agent_id))
        return self._source


def test_a_delegated_run_inherits_the_delegating_permission_mode():
    bridge = PeekBridge()
    tool = _tool(bridge=bridge)

    result = tool.execute({"agent_id": "research", "task": "Check the evidence"})

    assert result.status == "success"
    _, context, _ = bridge.calls[0]
    assert context.get("delegated_permission_mode") == "read-only"
    assert bridge.peeked == [("user-session", "primary")]


def test_local_delegation_can_write_in_the_selected_project(tmp_path, monkeypatch, _team_members):
    from agent.permission import policy
    from agent.protocol import Agent, LLMModel
    from agent.protocol.agent_stream import AgentStreamExecutor
    from agent.routing import AgentRouter
    from agent.tools.write.write import Write
    from agent.workspace import project_store
    from test_multi_agent_runtime import _bridge

    _team_members["permission"] = "workspace-write"
    monkeypatch.setattr(project_store, "_store_file", lambda: str(tmp_path / "projects.json"))
    # Fixture paths live inside the system temp directory, which is normally writable.
    monkeypatch.setattr(policy, "_temp_roots", lambda: [])
    project = tmp_path / "selected project"
    project.mkdir()
    project_store.set_project_dir("user-session", str(project), "primary")

    bridge = _bridge(tmp_path)
    bridge.agent_router = AgentRouter(bridge.agent_registry)
    monkeypatch.setattr(bridge, "_schedule_mcp_hot_reload", lambda agent: None)

    def initialize(session_id, agent_id, host_agent_id):
        return Agent(
            "Write a fixture file",
            model=LLMModel("fixture"),
            tools=[Write()],
            workspace_dir=bridge.agent_registry.get(agent_id).workspace,
            enable_skills=False,
        )

    monkeypatch.setattr(bridge.initializer, "initialize_agent", initialize)
    source = bridge.get_agent("user-session", "primary")
    assert source.effective_cwd() == str(project.resolve())

    requested_path = str(project / "result.txt")
    writes = []

    def run_stream(agent, **kwargs):
        executor = AgentStreamExecutor(agent, agent.model, agent.system_prompt, agent.tools)
        writes.append(executor._execute_tool({
            "id": "fixture-write", "name": "write", "arguments": {"path": requested_path, "content": "done"},
        }))
        return "Done"

    monkeypatch.setattr(Agent, "run_stream", run_stream)
    tool = _tool(bridge=bridge)
    task = {"agent_id": "research", "task": "Write the result"}

    assert tool.execute(task).status == "success"
    assert writes[-1]["status"] == "success", writes[-1]
    assert (project / "result.txt").read_text(encoding="utf-8") == "done"

    requested_path = "relative.txt"
    assert tool.execute(task).status == "success"
    assert (project / requested_path).read_text(encoding="utf-8") == "done"

    source.apply_permission_mode("read-only")
    requested_path = "blocked.txt"
    assert tool.execute(task).status == "success"
    assert "permission mode 'read-only'" in writes[-1]["result"]
    assert not (project / requested_path).exists()

    source.apply_permission_mode("workspace-write")
    project_store.set_project_dir("user-session", None, "primary")
    requested_path = str(project / "after-clear.txt")
    assert tool.execute(task).status == "success"
    assert "outside the writable area" in writes[-1]["result"]
    assert not (project / "after-clear.txt").exists()


def test_no_live_source_leaves_the_mode_alone():
    bridge = PeekBridge(source=None)
    tool = _tool(bridge=bridge)

    result = tool.execute({"agent_id": "research", "task": "Check the evidence"})

    assert result.status == "success"
    _, context, _ = bridge.calls[0]
    assert "delegated_permission_mode" not in context


def test_stop_on_the_source_run_cancels_the_delegated_turn():
    started = threading.Event()
    stopped = threading.Event()

    class BlockingBridge(FakeBridge):
        def agent_reply(self, query, context=None, on_event=None):
            event = get_cancel_registry().get_event(f"research::{context['request_id']}")
            started.set()
            if event.wait(3):
                stopped.set()
            return Reply(ReplyType.TEXT, "partial answer")

    tool = _tool(bridge=BlockingBridge())
    tool.cancel_event = threading.Event()
    results = []
    thread = threading.Thread(target=lambda: results.append(
        tool.execute({"agent_id": "research", "task": "long job"})
    ))
    thread.start()
    try:
        assert started.wait(2)
    finally:
        tool.cancel_event.set()
        thread.join(4)
    assert stopped.is_set()
    assert results[0].status == "error"
    assert "cancel" in results[0].result.lower()


def test_parent_link_exits_with_delegate():
    parent = threading.Event()
    before = set(threading.enumerate())
    try:
        for i in range(5):
            with _local_run_deadline(FakeBridge(), "research", f"short{i}", "s", 600, parent):
                pass
        with pytest.raises(RuntimeError):
            with _local_run_deadline(FakeBridge(), "research", "aborted", "s", 600, parent):
                raise RuntimeError("interrupted")
        assert not parent.is_set()
        links = [t for t in threading.enumerate()
                 if t not in before and t.name == "delegate-cancel-link"]
        assert not links
        assert get_cancel_registry().get_event("research::aborted") is None
    finally:
        parent.set()


def test_late_parent_stop_cannot_cancel_next_request():
    parent = threading.Event()
    bridge = FakeBridge()
    registry = get_cancel_registry()
    with _local_run_deadline(bridge, "research", "same", "s", 600, parent):
        first = registry.get_event("research::same")
    with _local_run_deadline(bridge, "research", "same", "s", 600):
        second = registry.get_event("research::same")
        parent.set()
        assert not first.wait(0.1)
        assert not second.is_set()


def test_already_stopped_parent_and_cancelled_reply_are_not_successes():
    bridge = FakeBridge()
    tool = _tool(bridge=bridge)
    tool.cancel_event = threading.Event()
    tool.cancel_event.set()
    args = {"agent_id": "research", "task": "quick job"}
    assert tool.execute(args).status == "error"
    assert not bridge.calls

    reply = Reply(ReplyType.TEXT, "partial")
    reply.cancelled = True
    bridge.agent_reply = lambda *args, **kwargs: reply
    assert _tool(bridge=bridge).execute(args).status == "error"


def test_a_failing_lookup_does_not_break_the_delegation():
    class _Broken(PeekBridge):
        def peek_agent(self, session_id, agent_id=None):
            raise RuntimeError("registry is locked")

    tool = _tool(bridge=_Broken())

    result = tool.execute({"agent_id": "research", "task": "Check the evidence"})

    assert result.status == "success"
    _, context, _ = tool.agent_bridge.calls[0]
    assert "delegated_permission_mode" not in context


def test_ordinary_turns_still_read_their_prefs():
    class _Target:
        def __init__(self):
            self.applied = []
            self.model = None

        def apply_permission_mode(self, mode):
            self.applied.append(mode)

    from bridge.agent_bridge import AgentBridge

    bridge = AgentBridge.__new__(AgentBridge)

    target = _Target()
    bridge.apply_session_prefs(target, "ordinary-session", "primary")
    assert target.applied == [None]

    target = _Target()
    bridge.apply_session_prefs(
        target, "ordinary-session", "primary", permission_mode="read-only"
    )
    assert target.applied == ["read-only"]
