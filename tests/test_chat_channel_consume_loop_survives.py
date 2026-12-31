"""The shared consume loop must survive one bad session."""

import queue
import threading
from unittest.mock import call, patch

import pytest

import channel.chat_channel as chat_mod
from channel.chat_channel import ChatChannel


def _channel():
    """A ChatChannel with its __init__ skipped (that would start the pump)."""
    channel = ChatChannel.__new__(ChatChannel)
    channel.futures = {}
    channel.sessions = {}
    channel.lock = threading.Lock()
    return channel


def test_empty_session_without_futures_is_retired():
    channel = _channel()
    channel.sessions["never-submitted"] = [queue.Queue(), threading.BoundedSemaphore(1)]

    channel._consume_session("never-submitted")

    assert "never-submitted" not in channel.sessions


def test_consume_continues_after_a_session_error():
    """The next session must be reached even when the first one raises."""

    class NextSession(BaseException):
        """Stop this channel synchronously, outside its per-session Exception handler."""

    channel = _channel()
    channel.sessions = {"busy": None, "next": None}
    with patch.object(channel, "_consume_session") as dispatch:
        dispatch.side_effect = [RuntimeError("pool is shutting down"), NextSession()]
        with pytest.raises(NextSession):
            channel.consume()

    assert dispatch.call_args_list == [call("busy"), call("next")]


def test_failed_submit_gives_the_session_slot_back():
    channel = _channel()
    pending = queue.Queue()
    pending.put({"context": "payload"})
    semaphore = threading.Semaphore(1)
    channel.sessions["busy"] = [pending, semaphore]

    with patch.object(chat_mod.handler_pool, "submit", side_effect=RuntimeError("pool is shutting down")):
        with pytest.raises(RuntimeError, match="pool is shutting down"):
            channel._consume_session("busy")

    assert semaphore.acquire(blocking=False), "the session slot leaked after a failed submit"


def test_a_healthy_session_is_still_dispatched():
    """The happy path is unchanged: a queued context reaches the executor."""
    channel = _channel()
    pending = queue.Queue()
    context = {"context": "payload"}
    pending.put(context)
    channel.sessions["ok"] = [pending, threading.Semaphore(1)]

    with patch.object(chat_mod.handler_pool, "submit") as submit:
        channel._consume_session("ok")

    assert submit.call_args[0][1] is context
    assert channel.sessions["ok"][0].empty()
