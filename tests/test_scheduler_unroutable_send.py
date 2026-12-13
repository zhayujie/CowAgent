"""A send() that cannot address its message must not read as delivered.

A scheduled push carries no inbound message, so WeChat customer service has no
`open_kfid` and WeCom bot callback mode has no `stream_id`. The scheduler treats
a silent return as "delivered" and then deletes a one-time task.
"""

import pytest

from agent.tools.scheduler import integration
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.wechat_kf import wechat_kf_channel
from channel.wecom_bot import wecom_bot_channel


def _wechat_kf():
    cls = wechat_kf_channel.WechatKfChannel.__wrapped__
    return cls.__new__(cls)


def _wecom_callback():
    cls = wecom_bot_channel.WecomBotChannel.__wrapped__
    ch = cls.__new__(cls)
    ch.mode = "webhook"
    return ch


CHANNELS = [
    ("wechat_kf", _wechat_kf, "open_kfid"),
    ("wecom_bot", _wecom_callback, "stream_id"),
]


@pytest.mark.parametrize("channel_type,make_channel,missing", CHANNELS)
def test_send_without_routing_data_raises(channel_type, make_channel, missing):
    context = Context(ContextType.TEXT, "reminder", {"receiver": "user-1", "msg": None})

    with pytest.raises(RuntimeError, match=missing):
        make_channel().send(Reply(ReplyType.TEXT, "reminder"), context)


@pytest.mark.parametrize("channel_type,make_channel,missing", CHANNELS)
def test_scheduled_reminder_is_reported_as_not_delivered(
        monkeypatch, channel_type, make_channel, missing):
    channel = make_channel()
    monkeypatch.setattr(integration, "_resolve_delivery_channel", lambda *_: channel)
    monkeypatch.setattr(integration, "_remember_delivered_output", lambda *a, **k: None)
    task = {"id": "t1", "action": {"content": "reminder", "receiver": "user-1",
                                   "channel_type": channel_type}}

    assert integration._execute_send_message(task, agent_bridge=None) is False
