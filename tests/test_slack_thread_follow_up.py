"""``mention_or_reply`` follows up in the bot's own threads, not in every thread.

``_should_reply_in_channel`` answered any message with a ``thread_ts``, so the bot
joined each thread two people had in a channel it was invited to.
"""
import pytest

from channel.slack import slack_channel as mod
from common.expired_dict import ExpiredDict


class _Client:
    """Slack Web API stand-in: the messages of one thread, or an error."""

    def __init__(self, messages=(), error=None):
        self.messages, self.error, self.calls = list(messages), error, []

    def conversations_replies(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {"ok": True, "messages": self.messages}


def _channel(monkeypatch, client):
    monkeypatch.setattr(mod, "conf", lambda: {})
    cls = mod.SlackChannel.__wrapped__
    ch = cls.__new__(cls)
    ch.bot_user_id = "UBOT"
    ch._client = client
    ch._received_msgs = ExpiredDict(3600)
    ch._bot_threads = ExpiredDict(3600)
    produced = []
    ch._compose_context = lambda ctype, content, **kwargs: mod.Context(ctype, content, kwargs)
    ch.produce = produced.append
    monkeypatch.setattr("agent.team_addressing.stamp_speaker_from_channel", lambda *a: None)
    return ch, produced


def _event(ts, text="hello", **extra):
    return {"type": "message", "user": "U1", "channel": "C1", "channel_type": "channel",
            "ts": ts, "text": text, **extra}


def test_a_thread_between_people_is_left_alone(monkeypatch):
    client = _Client([{"user": "U1", "text": "lunch?"}, {"user": "U2", "text": "sure"}])
    ch, produced = _channel(monkeypatch, client)

    ch._handle_message_event(_event("2.0", thread_ts="1.0", parent_user_id="U1"))
    ch._handle_message_event(_event("3.0", thread_ts="1.0", parent_user_id="U1"))

    assert produced == []
    assert client.calls == [{"channel": "C1", "ts": "1.0", "limit": 999}]


@pytest.mark.parametrize("mention", [_event("1.0", "<@UBOT> hi"), _event("1.5", "<@UBOT> hi", thread_ts="1.0")])
def test_a_thread_is_followed_after_a_mention(monkeypatch, mention):
    client = _Client([{"user": "U1", "text": "lunch?"}])
    ch, produced = _channel(monkeypatch, client)
    ch._handle_message_event(_event("1.2", thread_ts="1.0", parent_user_id="U1"))
    assert produced == []

    ch._handle_event(mention, is_group=True)
    ch._handle_message_event(_event("2.0", "and now?", thread_ts="1.0", parent_user_id="U1"))

    assert len(produced) == 2


@pytest.mark.parametrize("messages", [
    [{"user": "U1", "text": "question"}, {"user": "UBOT", "bot_id": "B1", "text": "answer"}],
    [{"user": "U1", "text": "<@UBOT> question"}],
])
def test_a_thread_from_before_a_restart_is_followed(monkeypatch, messages):
    ch, produced = _channel(monkeypatch, _Client(messages))

    ch._handle_message_event(_event("2.0", thread_ts="1.0", parent_user_id="U1"))

    assert len(produced) == 1


def test_replies_to_a_message_of_the_bot_need_no_lookup(monkeypatch):
    client = _Client()
    ch, produced = _channel(monkeypatch, client)

    ch._handle_message_event(_event("2.0", thread_ts="1.0", parent_user_id="UBOT"))

    assert len(produced) == 1 and client.calls == []


def test_a_thread_that_cannot_be_read_is_answered(monkeypatch):
    ch, produced = _channel(monkeypatch, _Client(error=RuntimeError("missing_scope")))

    ch._handle_message_event(_event("2.0", thread_ts="1.0", parent_user_id="U1"))

    assert len(produced) == 1


def test_a_channel_message_outside_a_thread_is_left_alone(monkeypatch):
    ch, produced = _channel(monkeypatch, _Client())

    ch._handle_message_event(_event("2.0"))

    assert produced == []
