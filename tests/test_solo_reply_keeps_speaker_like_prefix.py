"""A solo conversation's reply keeps text that only looks like a speaker label.

Speaker labels (``[Name]``, ``Name：``) are stripped because a team transcript
shows them and the model may copy one. A solo conversation shows none, so a
reply that starts with the Agent's name or id (an AWS ``[default]`` profile, a
``default:`` YAML key) is real content and must reach the user unchanged.
"""

import threading
from types import SimpleNamespace

import pytest

from agent.memory.conversation_store import ConversationStore
from agent.protocol.agent_stream import AgentStreamExecutor
from agent.registry import AgentRegistry
from bridge.agent_bridge import AgentBridge
from bridge.context import Context, ContextType


def _text(role, text):
    return {"role": role, "content": [{"type": "text", "text": text}]}


class _Agent:
    def __init__(self, answer):
        self.answer = answer
        self.messages = []
        self.messages_lock = threading.RLock()
        self.tools = []
        self.model = SimpleNamespace()
        self.workspace_dir = None

    def run_stream(self, user_message, on_event=None, on_executor=None, **_):
        executor = SimpleNamespace(messages=list(self.messages), run_user_message=None)
        executor.run_start_index = lambda: AgentStreamExecutor.run_start_index(executor)
        if on_executor:
            on_executor(executor)
        executor.run_user_message = _text("user", user_message)
        executor.messages += [executor.run_user_message, _text("assistant", self.answer)]
        self._last_run_new_messages = executor.messages[executor.run_start_index():]
        self.messages = executor.messages
        return self.answer


@pytest.fixture
def reply_for(tmp_path, monkeypatch):
    from agent.workspace import session_prefs

    store = ConversationStore(tmp_path / "conversations.db")
    monkeypatch.setattr("agent.evolution.trigger.note_user_turn", lambda *a, **k: None)
    monkeypatch.setattr("agent.evolution.trigger.mark_run_active", lambda *a, **k: None)

    def run(answer, settings, members=None, speaker=None):
        monkeypatch.setattr(
            session_prefs, "get_prefs",
            lambda sid, aid=None: {"members": list(members)} if members else {},
        )
        registry = AgentRegistry.from_config(settings)
        bridge = object.__new__(AgentBridge)
        bridge.agent_registry = registry
        bridge._agent_instances = {}
        bridge._agents_lock = threading.RLock()
        bridge.get_conversation_store = lambda agent_id=None: store
        bridge.route_context = lambda context: registry.default_agent_id
        bridge._seed_team_members = lambda *args, **kwargs: None
        bridge._schedule_mcp_hot_reload = lambda agent: None
        agent = _Agent(answer)
        bridge.get_agent = lambda **kwargs: agent
        kwargs = {"session_id": "s1", "channel_type": "web"}
        if speaker:
            kwargs["speaker_agent_id"] = speaker
        context = Context(ContextType.TEXT, "q", kwargs)
        reply = bridge.agent_reply("q", context=context)
        rows = store.load_messages("s1", max_turns=100)
        stored = rows[-1]["content"][0]["text"]
        return reply.content, stored

    return run


@pytest.mark.parametrize("answer", [
    "[default]\naws_access_key_id = AKIA123",
    "default: 30s is used when unset",
    "CowAgent: an AI agent framework",
])
def test_solo_reply_is_not_stripped(reply_for, tmp_path, answer):
    # A single-agent install: the roster is the built-in "default" / "CowAgent".
    content, stored = reply_for(answer, {"agent_workspace": str(tmp_path / "cow")})

    assert content == answer
    assert stored == answer


def _team(tmp_path):
    return {
        "default_agent_id": "lead",
        "agents": [
            {"id": "lead", "name": "Lead", "workspace": str(tmp_path / "lead")},
            {"id": "dev", "name": "Dev", "workspace": str(tmp_path / "dev")},
        ],
    }


def test_team_reply_still_drops_a_copied_label(reply_for, tmp_path):
    content, stored = reply_for("[Lead] the repo is here", _team(tmp_path), members=["dev"])

    assert content == "the repo is here"
    assert stored == "the repo is here"


def test_addressed_teammate_reply_still_drops_a_copied_label(reply_for, tmp_path):
    content, stored = reply_for("Lead: the repo is here", _team(tmp_path), speaker="dev")

    assert content == "the repo is here"
    assert stored == "the repo is here"
