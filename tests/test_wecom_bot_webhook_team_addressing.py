"""A webhook (callback mode) message naming a teammate goes to that teammate.

The long-connection path reads a leading "@teammate" off the message and hands
the turn to them. The webhook path builds the same context, so a team bot must
behave the same whichever transport it runs on.
"""

import threading

import pytest


@pytest.fixture
def team_channel(tmp_path, monkeypatch):
    import channel.file_cache as cache_module
    from agent.registry import AgentProfile, AgentRegistry, set_agent_registry
    from channel.channel import Channel
    from channel.wecom_bot import wecom_bot_channel as module
    from common.expired_dict import ExpiredDict

    set_agent_registry(AgentRegistry(
        [
            AgentProfile(id="agent-abc", name="CowAgent", workspace=str(tmp_path / "cow")),
            AgentProfile(id="ops", name="Ops", workspace=str(tmp_path / "ops")),
        ],
        "agent-abc",
    ))
    cls = module.WecomBotChannel.__wrapped__
    channel = cls.__new__(cls)
    Channel.__init__(channel)
    channel.channel_type = "wecom_bot"
    channel.received_msgs = ExpiredDict(3600)
    channel._callback_streams = ExpiredDict(600)
    channel._callback_lock = threading.Lock()
    channel.apply_instance("wecom-team", "agent-abc", members=["ops"])
    produced = []
    channel.produce = produced.append
    monkeypatch.setattr(module, "conf", lambda: {"image_create_prefix": []})
    cache = cache_module.FileCache()
    monkeypatch.setattr(cache_module, "get_file_cache", lambda: cache)
    yield channel, produced
    set_agent_registry(None)


def _message(msg_id, text, chattype="single"):
    body = {
        "msgid": msg_id, "msgtype": "text", "chattype": chattype,
        "from": {"userid": "wecom-user"},
        "text": {"content": text},
    }
    if chattype == "group":
        body["chatid"] = "wecom-group"
    return body


def test_webhook_message_naming_a_teammate_goes_to_it(team_channel):
    channel, produced = team_channel
    channel._callback_handle_message(_message("m1", "@Ops check the logs"))

    [context] = produced
    assert context.get("speaker_agent_id") == "ops"


def test_webhook_group_message_naming_a_teammate_goes_to_it(team_channel):
    channel, produced = team_channel
    channel._callback_handle_message(
        _message("m2", "@CowBot @Ops check the logs", chattype="group")
    )

    [context] = produced
    assert context.get("speaker_agent_id") == "ops"


def test_webhook_message_naming_nobody_stays_with_the_owner(team_channel):
    channel, produced = team_channel
    channel._callback_handle_message(_message("m3", "check the logs"))

    [context] = produced
    assert "speaker_agent_id" not in context
