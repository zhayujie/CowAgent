"""Admission belongs to the terminal. Identity and mode stay authoritative."""
from types import SimpleNamespace

import pytest

from agent import _claude_mem
from agent.memory.terminal_decisions import admit, decision_context
from agent.workspace import session_prefs
from bridge.context import Context, ContextType


TEXT = "What was the previous Cedar queue?"


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude-mem-host").mkdir()
    monkeypatch.setattr(session_prefs, "get_prefs", lambda *a: {})
    monkeypatch.setattr("agent.permission.global_mode", lambda: "full-access")
    context = Context(ContextType.TEXT, TEXT, dict(
        agent_id="owner", session_id="abc", channel_type="terminal",
        origin_ctype=ContextType.TEXT, isgroup=False,
    ))
    calls = []

    def turn(**request):
        calls.append(request)
        return ["Our Cedar queue is Red."]

    monkeypatch.setattr(_claude_mem, "turn", turn)
    return SimpleNamespace(
        _current_context=context, _current_agent_id="owner", _current_session_id="abc",
        model=SimpleNamespace(agent_id="owner", channel_type="terminal"),
        workspace_dir=str(tmp_path), memory_manager=object(), project_dir=None,
        effective_permission_mode=lambda: "full-access", calls=calls,
    )


def test_only_the_original_event_is_admitted_once(agent):
    assert not decision_context(agent, TEXT)
    admit(agent._current_context, "edited")
    assert not decision_context(agent, TEXT)
    admit(agent._current_context, TEXT)
    assert "Our Cedar queue is Red." in decision_context(agent, TEXT)
    assert not decision_context(agent, TEXT)
    assert len(agent.calls) == 1
    assert agent.calls[0]["agent"] == "owner"
    assert agent.calls[0]["workspace"] == agent.workspace_dir
    assert len(agent.calls[0]["event_id"]) == 32


@pytest.mark.parametrize("key,value", [
    ("isgroup", True), ("is_delegated_task", True), ("is_task", True), ("channel_type", "web"), ("agent_id", "other"),
    ("session_id", "sibling"), ("sensitive", True), ("members", ["other"]),
    ("images", ["img"]), ("origin_ctype", ContextType.VOICE), ("is_scheduled_task", True),
])
def test_restricted_inputs_never_reach_provider(agent, key, value):
    admit(agent._current_context, TEXT)
    agent._current_context[key] = value
    assert not decision_context(agent, TEXT)
    assert agent.calls == []


@pytest.mark.parametrize("condition", [
    "guest", "project", "speaker", "mode", "memory", "team", "edited", "reset", "broken",
])
def test_protected_sessions_and_fallback(agent, condition, monkeypatch):
    admit(agent._current_context, TEXT)
    if condition == "guest":
        agent.guest_slug = "visitor"
    if condition == "project":
        agent.project_dir = "/other"
    if condition == "speaker":
        agent.model.agent_id = "speaker"
    if condition == "mode":
        agent.effective_permission_mode = lambda: "read-only"
    if condition == "memory":
        agent.memory_manager = None
    if condition == "team":
        monkeypatch.setattr(session_prefs, "get_prefs", lambda *a: {"members": ["bot"]})
    if condition == "broken":
        def unavailable(**kwargs):
            raise OSError("temporarily unavailable")
        monkeypatch.setattr(_claude_mem, "turn", unavailable)
    text = TEXT if condition != "edited" else "rewritten"
    assert not decision_context(agent, text, reset=condition == "reset")
    assert not decision_context(agent, TEXT)
    assert agent.calls == []
