"""A scheduled task handed off to the task board must carry the resolved
permission mode into its origin. The runner reads only origin.permission_mode,
so without it a run from a restricted conversation falls back to full-access
and a later conversation downgrade never reaches it.
"""

from unittest.mock import patch

import pytest

from agent.task.runner import handoff_scheduled_task


def _sched_task(**action):
    return {
        "id": "s1",
        "name": "nightly",
        "agent_id": "a1",
        "action": {
            "type": "agent_task",
            "task_description": "clean up the build folder",
            "receiver": "chat-1",
            "channel_type": "web",
            "notify_session_id": "chat-1",
            "origin_session_id": "chat-1",
            "origin_agent_id": "a1",
            **action,
        },
    }


@pytest.fixture
def prefs(monkeypatch):
    pins = {}

    def get_prefs(session_id, agent_id=None):
        mode = pins.get((session_id, agent_id))
        return {"permission": mode} if mode else {}

    monkeypatch.setattr("agent.workspace.session_prefs.get_prefs", get_prefs)
    monkeypatch.setattr("agent.permission.global_mode", lambda: "full-access")
    return pins


def _handoff(sched_task, agent_id="a1"):
    captured = {}

    class _Store:
        def count_tasks(self, **kwargs):
            return 0

    def fake_create_task(**kwargs):
        captured["origin"] = kwargs.get("origin")

    with patch("agent.task.runner.is_enabled", return_value=True), \
            patch("agent.task.runner.st.get_task_store", return_value=_Store()), \
            patch("agent.task.runner.create_task", side_effect=fake_create_task):
        assert handoff_scheduled_task(sched_task, agent_id) is True
    return captured["origin"]


@pytest.mark.parametrize(
    "recorded,pinned,expected",
    [
        ("workspace-write", "workspace-write", "workspace-write"),
        ("workspace-write", "read-only", "read-only"),   # later downgrade
        ("read-only", "workspace-write", "read-only"),   # never escalate
    ],
)
def test_handoff_uses_the_stricter_mode(prefs, recorded, pinned, expected):
    prefs[("chat-1", "a1")] = pinned
    origin = _handoff(_sched_task(permission_mode=recorded))
    assert origin.get("permission_mode") == expected


def test_handoff_without_recorded_mode_follows_the_conversation(prefs):
    prefs[("chat-1", "a1")] = "read-only"
    task = _sched_task()
    task["action"].pop("permission_mode", None)
    assert _handoff(task).get("permission_mode") == "read-only"


def test_handoff_keeps_the_other_origin_fields(prefs):
    origin = _handoff(_sched_task(permission_mode="read-only"))
    assert origin["channel_type"] == "web"
    assert origin["receiver"] == "chat-1"
    assert origin["session_id"] == "chat-1"
    assert origin["agent_id"] == "a1"
    assert origin["trigger"] == "scheduled"
