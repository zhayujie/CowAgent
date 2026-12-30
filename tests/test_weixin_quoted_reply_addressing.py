"""A reply that quotes a message can still hand the turn to a teammate.

Weixin puts the quote in front of the user's text ("[引用: ...]"). The
leading "@teammate" is in what the user wrote, so that is the text the
address is read from.
"""
import pytest

from channel.weixin.weixin_channel import WeixinChannel
from channel.weixin.weixin_message import ITEM_TEXT


def _raw(message_id, text, quoted=None):
    item = {"type": ITEM_TEXT, "text_item": {"text": text}}
    if quoted:
        item["ref_msg"] = {"message_item": {"type": ITEM_TEXT, "text_item": {"text": quoted}}}
    return {
        "message_type": 1,
        "message_id": message_id,
        "from_user_id": "wx_user",
        "to_user_id": "wx_bot",
        "item_list": [item],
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
    channel = WeixinChannel.new_instance()
    channel.apply_instance("weixin-team", "agent-abc", members=["ops"])
    produced = []
    monkeypatch.setattr(channel, "produce", produced.append)
    channel.produced = produced
    yield channel
    set_agent_registry(None)


def test_plain_message_naming_a_teammate_goes_to_it(team_channel):
    team_channel._process_message(_raw("m_plain", "@Ops check the logs"))

    [context] = team_channel.produced
    assert context.get("speaker_agent_id") == "ops"


def test_quoted_reply_naming_a_teammate_goes_to_it(team_channel):
    team_channel._process_message(
        _raw("m_quoted", "@Ops check the logs", quoted="Deploy failed at step 3")
    )

    [context] = team_channel.produced
    assert context.content.startswith("[引用: Deploy failed at step 3]")
    assert context.get("speaker_agent_id") == "ops"
