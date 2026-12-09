"""Requests without an SSE log (stream: false, scheduler pushes) are not kept forever."""

import threading
from queue import Queue
from types import SimpleNamespace

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.web import web_channel


WebChannel = dict(zip(
    web_channel.WebChannel.__code__.co_freevars,
    (cell.cell_contents for cell in web_channel.WebChannel.__closure__),
))["cls"]

TTL = WebChannel.UNTRACKED_REQUEST_TTL_SECONDS


def _channel():
    channel = SimpleNamespace(
        NOT_SUPPORT_REPLYTYPE=[],
        sse_streams={},
        _sse_streams_lock=threading.RLock(),
        request_to_session={},
        request_to_agent={},
        session_queues={},
        UNTRACKED_REQUEST_TTL_SECONDS=TTL,
        _session_queue_key=lambda session_id, agent_id=None: session_id,
    )
    channel.sweep = lambda now: WebChannel._sweep_untracked_requests(channel, now=now)
    return channel


def test_polling_request_is_forgotten_after_the_ttl():
    channel = _channel()
    channel.request_to_session["poll"] = "s1"
    channel.request_to_agent["poll"] = "primary"

    # First sighting starts the clock; nothing is dropped yet.
    assert channel.sweep(1000.0) == 0
    assert channel.sweep(1000.0 + TTL - 1) == 0
    assert "poll" in channel.request_to_session

    assert channel.sweep(1000.0 + TTL) == 1
    assert channel.request_to_session == {}
    assert channel.request_to_agent == {}
    assert channel._untracked_request_seen == {}


def test_sse_requests_are_left_to_the_sse_sweeper():
    channel = _channel()
    channel.request_to_session["sse"] = "s1"
    channel.request_to_agent["sse"] = "primary"
    channel.sse_streams["sse"] = web_channel.SSEStreamState()

    assert channel.sweep(0.0) == 0
    assert channel.sweep(10 * TTL) == 0
    assert channel.request_to_session == {"sse": "s1"}


def test_scheduler_request_without_agent_entry_is_forgotten_too():
    # integration._execute_agent_task fills only request_to_session.
    channel = _channel()
    channel.request_to_session["scheduler_t1_ab"] = "s1"

    channel.sweep(0.0)
    assert channel.sweep(TTL) == 1
    assert channel.request_to_session == {}


def test_bookkeeping_for_requests_dropped_elsewhere_is_released():
    channel = _channel()
    channel.request_to_session["r"] = "s1"
    channel.sweep(0.0)
    del channel.request_to_session["r"]  # e.g. _drop_sse_request

    channel.sweep(1.0)
    assert channel._untracked_request_seen == {}


def test_a_late_reply_still_reaches_the_poll_queue():
    channel = _channel()
    channel.session_queues["s1"] = Queue()
    context = Context(ContextType.TEXT, "hi")
    context["request_id"] = "forgotten"
    context["receiver"] = "s1"
    context["session_id"] = "s1"

    WebChannel.send(channel, Reply(ReplyType.TEXT, "late answer"), context)

    queued = channel.session_queues["s1"].get_nowait()
    assert queued["content"] == "late answer"
    assert queued["request_id"] == "forgotten"
