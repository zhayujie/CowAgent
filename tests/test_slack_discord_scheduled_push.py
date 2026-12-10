"""A scheduled push reuses `channel.send`, and its context carries only
`receiver` -- `agent/task/origin.delivery_context` says so in its own docstring:
"a context that lets ``channel.send`` reach the origin, as scheduled deliveries
build it".

Slack and Discord read a private key instead, and `send()` answered a context
without it by logging a warning and returning. That silent return is what
`weixin_channel.send` raises to avoid:

    Raise rather than return: a scheduled push routes through this same send(),
    and the scheduler treats a silent return as "delivered" and deletes a
    one-time task.

`integration._deliver_result` only notices an exception, so the delivery was
recorded as done and the one-time task was removed -- the reminder never went
out and could not be retried.
"""
import asyncio
import threading
from types import SimpleNamespace

import pytest

from agent.task.origin import delivery_context
from bridge.reply import Reply, ReplyType
from channel.discord.discord_channel import DiscordChannel
from channel.slack.slack_channel import SlackChannel


def _slack(posted):
    ch = SlackChannel.__wrapped__.__new__(SlackChannel.__wrapped__)
    ch._client = SimpleNamespace(chat_postMessage=lambda **kw: posted.append(kw))
    return ch


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def _discord(loop, posted):
    async def send(content=None, **kwargs):
        posted.append(content)

    ch = DiscordChannel.__wrapped__.__new__(DiscordChannel.__wrapped__)
    ch._loop = loop
    ch._client = SimpleNamespace(get_channel=lambda _id: SimpleNamespace(send=send))
    return ch


def _scheduled(channel_type, receiver):
    """Exactly what a scheduled delivery builds (see `send_to_origin`)."""
    return delivery_context(
        {"channel_type": channel_type, "receiver": receiver, "session_id": "s-1"},
        "9 点的会",
    )


def test_a_scheduled_push_reaches_the_slack_channel_it_names():
    posted = []
    context = _scheduled("slack", "C0123")

    _slack(posted).send(Reply(ReplyType.TEXT, "9 点的会"), context)

    assert [kw["channel"] for kw in posted] == ["C0123"]
    assert posted[0]["text"] == "9 点的会"


def test_a_scheduled_push_reaches_the_discord_channel_it_names(loop):
    posted = []
    context = _scheduled("discord", "8675309")

    _discord(loop, posted).send(Reply(ReplyType.TEXT, "9 点的会"), context)

    assert posted == ["9 点的会"]


def test_slack_raises_when_it_has_no_channel_to_send_to():
    """`_deliver_result` retries and records a failure only for an exception."""
    with pytest.raises(RuntimeError, match="channel"):
        _slack([]).send(Reply(ReplyType.TEXT, "hi"), {})


def test_discord_raises_when_it_has_no_channel_to_send_to(loop):
    with pytest.raises(RuntimeError, match="channel"):
        _discord(loop, []).send(Reply(ReplyType.TEXT, "hi"), {})


def test_slack_raises_when_the_client_is_not_ready():
    ch = SlackChannel.__wrapped__.__new__(SlackChannel.__wrapped__)
    ch._client = None

    with pytest.raises(RuntimeError, match="[Ss]lack"):
        ch.send(Reply(ReplyType.TEXT, "hi"), {"slack_channel": "C1"})


def test_discord_raises_when_the_client_is_not_ready():
    ch = DiscordChannel.__wrapped__.__new__(DiscordChannel.__wrapped__)
    ch._loop = None
    ch._client = None

    with pytest.raises(RuntimeError, match="[Dd]iscord"):
        ch.send(Reply(ReplyType.TEXT, "hi"), {"discord_channel_id": 1})
