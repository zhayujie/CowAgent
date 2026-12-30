"""A reply that quotes a message can still hand the turn to a teammate.

The agent sees a quoted reply as "[Quoted message] ... [/Quoted message]"
followed by what the user wrote. The leading "@teammate" is in what the user
wrote, so that is the text the address is read from.
"""
import json
from types import SimpleNamespace

import pytest

from channel.feishu.feishu_channel import FeiShuChanel


def _event(message_id, text, parent_id=None):
    message = {
        "message_id": message_id,
        "chat_id": "oc_chat",
        "chat_type": "p2p",
        "message_type": "text",
        "content": json.dumps({"text": text}),
    }
    if parent_id:
        message["parent_id"] = parent_id
    return {
        "app_id": "cli_bot",
        "sender": {"sender_id": {"open_id": "ou_user"}, "sender_type": "user"},
        "message": message,
    }


@pytest.fixture
def team_channel(tmp_path, monkeypatch):
    from agent.registry import AgentProfile, AgentRegistry, set_agent_registry

    set_agent_registry(AgentRegistry(
        [
            AgentProfile(id="agent-abc", name="CowAgent", workspace=str(tmp_path / "cow")),
            AgentProfile(id="ops", name="Ops", workspace=str(tmp_path / "ops")),
        ],
        "agent-abc",
    ))
    monkeypatch.setattr("channel.feishu.feishu_channel._ensure_lark_imported", lambda: None)
    quoted = {"msg_type": "text", "body": {"content": json.dumps({"text": "Deploy failed at step 3"})}}
    monkeypatch.setattr(
        "channel.feishu.feishu_message.requests.get",
        lambda **kwargs: SimpleNamespace(
            status_code=200, json=lambda: {"code": 0, "data": {"items": [quoted]}}
        ),
    )
    channel = FeiShuChanel.new_instance()
    channel.apply_instance(
        "feishu-team", "agent-abc", {"feishu_app_id": "cli_bot"}, members=["ops"]
    )
    monkeypatch.setattr(channel, "fetch_access_token", lambda: "tenant-token")
    monkeypatch.setattr(channel, "_make_feishu_stream_callback", lambda *_: None)
    produced = []
    monkeypatch.setattr(channel, "produce", produced.append)
    channel.produced = produced
    yield channel
    set_agent_registry(None)


def test_plain_message_naming_a_teammate_goes_to_it(team_channel):
    team_channel._handle_message_event(_event("om_plain", "@Ops check the logs"))

    [context] = team_channel.produced
    assert context.get("speaker_agent_id") == "ops"


def test_quoted_reply_naming_a_teammate_goes_to_it(team_channel):
    team_channel._handle_message_event(
        _event("om_quoted", "@Ops check the logs", parent_id="om_parent")
    )

    [context] = team_channel.produced
    assert context.content.startswith("[Quoted message]\nDeploy failed at step 3")
    assert context.get("speaker_agent_id") == "ops"
