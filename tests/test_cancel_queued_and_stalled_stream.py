"""Stopping a turn works even when it is queued, or its model call is silent."""

import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent.protocol import cancel as cancel_mod
from agent.protocol.agent_stream import _STREAM_CANCELLED, _iter_with_cancel
from agent.protocol.cancel import CancelTokenRegistry
from channel.chat_channel import ChatChannel
from common.dequeue import Dequeue


class PreCancelTest(unittest.TestCase):
    def test_cancel_before_registration_stops_the_run_when_it_registers(self):
        registry = CancelTokenRegistry()
        registry.precancel("req-1")
        self.assertTrue(registry.register("req-1", "s1").is_set())

    def test_other_requests_are_not_affected(self):
        registry = CancelTokenRegistry()
        registry.precancel("req-1")
        self.assertFalse(registry.register("req-2", "s1").is_set())

    def test_the_mark_is_used_once(self):
        registry = CancelTokenRegistry()
        registry.precancel("req-1")
        registry.register("req-1", "s1")
        registry.unregister("req-1")
        self.assertFalse(registry.register("req-1", "s1").is_set())

    def test_an_expired_mark_is_ignored(self):
        registry = CancelTokenRegistry()
        registry.precancel("old")
        registry._precancelled["old"] -= cancel_mod._PRECANCEL_TTL_SECONDS + 1
        registry.precancel("new")  # pruning happens on the next mark
        self.assertNotIn("old", registry._precancelled)

    def test_an_expired_mark_is_ignored_even_without_a_new_cancel(self):
        registry = CancelTokenRegistry()
        registry.precancel("old")
        registry._precancelled["old"] -= cancel_mod._PRECANCEL_TTL_SECONDS + 1
        self.assertFalse(registry.register("old", "s1").is_set())
        self.assertNotIn("old", registry._precancelled)

    def test_a_request_registering_after_the_queue_check_is_cancelled_once(self):
        registry = CancelTokenRegistry()
        self.assertFalse(registry.cancel_request("r1"))
        running = registry.register("r1", "s1")
        registry.precancel("r1")
        self.assertTrue(running.is_set())
        registry.unregister("r1")
        self.assertFalse(registry.register("r1", "s1").is_set())


class _Msg:
    def __init__(self, msg_id):
        self.msg_id = msg_id


class _Ctx(dict):
    pass


def _channel_with_queue(queue_key, contexts):
    channel = ChatChannel.__new__(ChatChannel)
    channel.lock = threading.RLock()
    queue = Dequeue()
    for ctx in contexts:
        queue.put(ctx)
    channel.sessions = {queue_key: [queue, threading.BoundedSemaphore(1)]}
    channel.futures = {}
    return channel


class CancelQueuedMessageTest(unittest.TestCase):
    def test_stop_rechecks_the_request_before_cancelling_the_whole_session(self):
        from bridge.agent_bridge import AgentBridge
        from channel.web.core.channel import WebChannel

        registry = CancelTokenRegistry()
        other = registry.register("r2", "s1")
        channel = object.__new__(WebChannel.__wrapped__)
        channel.request_to_agent = {"r1": "main"}
        channel.sse_streams = {}
        bridge = AgentBridge.__new__(AgentBridge)
        bridge.agent_registry = SimpleNamespace(default_agent_id="main")

        def dispatch(*args, **kwargs):
            # It left the queue but registered just after the last token lookup.
            registry.register("r1", "s1")
            return 0, False

        channel.cancel_message = dispatch
        payload = json.dumps({"request_id": "r1", "session_id": "s1"})
        with patch("agent.protocol.get_cancel_registry", return_value=registry), \
                patch("bridge.bridge.Bridge", return_value=SimpleNamespace(get_agent_bridge=lambda: bridge)), \
                patch("web.data", return_value=payload):
            result = json.loads(channel.cancel_request())

        self.assertTrue(registry.get_event("r1").is_set())
        self.assertFalse(other.is_set())
        self.assertEqual(result["cancelled"], 1)

    def test_a_queued_web_turn_is_removed_by_its_request_id(self):
        first = _Ctx(msg=_Msg("m1"), request_id="req-1")
        second = _Ctx(msg=_Msg("m2"), request_id="req-2")
        channel = _channel_with_queue("s1", [first, second])
        with patch.object(ChatChannel, "_queue_key", return_value="s1"):
            removed, active = channel.cancel_message("s1", "req-1")
        self.assertEqual((removed, active), (1, False))
        left = channel.sessions["s1"][0]
        self.assertEqual(left.qsize(), 1)
        self.assertIs(left.get_nowait(), second)

    def test_an_unknown_request_id_removes_nothing(self):
        only = _Ctx(msg=_Msg("m1"), request_id="req-1")
        channel = _channel_with_queue("s1", [only])
        with patch.object(ChatChannel, "_queue_key", return_value="s1"):
            removed, _ = channel.cancel_message("s1", "nope")
        self.assertEqual(removed, 0)
        self.assertEqual(channel.sessions["s1"][0].qsize(), 1)


class CancelWhileSilentTest(unittest.TestCase):
    def test_a_cancel_is_seen_while_no_chunk_arrives(self):
        release = threading.Event()

        def silent_stream():
            release.wait(10)
            yield "late"

        cancel = threading.Event()
        threading.Timer(0.2, cancel.set).start()
        started = time.monotonic()
        try:
            out = list(_iter_with_cancel(silent_stream(), cancel, poll=0.05))
        finally:
            release.set()
        self.assertEqual(out, [_STREAM_CANCELLED])
        self.assertLess(time.monotonic() - started, 3)

    def test_chunks_pass_through_in_order(self):
        out = list(_iter_with_cancel(iter(["a", "b", "c"]), threading.Event(), poll=0.05))
        self.assertEqual(out, ["a", "b", "c"])

    def test_without_a_cancel_event_the_stream_is_read_directly(self):
        self.assertEqual(list(_iter_with_cancel(iter([1, 2]), None)), [1, 2])

    def test_a_stream_error_reaches_the_caller(self):
        def broken():
            yield "a"
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            list(_iter_with_cancel(broken(), threading.Event(), poll=0.05))


if __name__ == "__main__":
    unittest.main()
