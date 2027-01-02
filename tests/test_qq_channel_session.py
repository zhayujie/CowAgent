"""QQ channel: one live session, and API rejections that say why.

The channel can be started again on the same instance (a restart does exactly
that), and the QQ platform pushes events to every open session — so a leftover
socket turns into duplicate replies. Separately, both credential and gateway
failures used to be reported without the platform's own error body, which is
the only thing that tells an IP-allowlist rejection from a bad secret.
"""

import json
import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_channel():
    from channel.qq import qq_channel
    # @singleton hands back a factory function; the class lives in its closure.
    cls = next(cell.cell_contents for cell in qq_channel.QQChannel.__closure__
               if isinstance(cell.cell_contents, type))
    ch = cls.__new__(cls)
    ch._ws = None
    ch._generation = 0
    ch._last_api_error = ""
    ch._access_token = "token"
    ch._token_expires_at = float("inf")
    ch._token_lock = threading.Lock()
    ch._stop_event = MagicMock()
    ch._connected = False
    ch._session_id = None
    ch._last_seq = None
    ch._can_resume = False
    ch._reconnect_requested = False
    ch._heartbeat_thread = None
    ch._heartbeat_ws = None
    ch._heartbeat_interval = 45000
    ch._last_heartbeat_ack = 0.0
    return ch


class _FakeApp:
    """Stands in for websocket.WebSocketApp; each instance plays one scripted session.

    Like websocket-client < 1.6, run_forever returns without calling on_close
    when the socket was closed locally.
    """

    def __init__(self, script, url, on_open, on_message, on_error, on_close):
        self.script = script
        self.on_message = on_message
        self.on_close = on_close
        self.sent = []
        self.closed = False

    def run_forever(self, **kwargs):
        for frame in self.script(self):
            if self.closed:
                return
            self.on_message(self, json.dumps(frame))

    def send(self, data):
        self.sent.append(json.loads(data))

    def close(self, **kwargs):
        self.closed = True


class SessionLifecycleTest(unittest.TestCase):

    def test_stop_supersedes_the_open_session(self):
        ch = _make_channel()
        ch._ws = MagicMock()

        ch.stop()

        self.assertEqual(ch._generation, 1, "stop must invalidate the old session")
        self.assertIsNone(ch._ws)
        self.assertFalse(ch._connected)


_HELLO = {"op": 10, "d": {"heartbeat_interval": 45000}}
_RECONNECT = {"op": 7}


def _ready(session_id):
    return {"op": 0, "t": "READY", "s": 1,
            "d": {"session_id": session_id, "user": {"username": "bot"}}}


class ReconnectLoopTest(unittest.TestCase):
    """A session that ends for any reason is followed by a new one until stop().

    Reconnecting used to hang off on_close, which websocket-client < 1.6 skips
    when the socket is closed locally, so a server-requested reconnect left the
    bot offline for good.
    """

    def _run(self, ch, scripts, urls=None):
        apps = []

        def make_app(url, **callbacks):
            app = _FakeApp(scripts[len(apps)], url, **callbacks)
            apps.append(app)
            return app

        ch._stop_event = threading.Event()
        url_patch = (patch.object(ch, "_get_ws_url", side_effect=urls) if urls
                     else patch.object(ch, "_get_ws_url", return_value="wss://example/ws"))
        with url_patch, \
             patch.object(ch, "report_startup_success"), \
             patch("channel.qq.qq_channel.websocket.WebSocketApp", side_effect=make_app), \
             patch("channel.qq.qq_channel.RESUME_DELAY_SECONDS", 0), \
             patch("channel.qq.qq_channel.RECONNECT_DELAY_SECONDS", 0):
            ch._start_ws()
        ch._stop_event.set()
        return apps

    def test_a_server_requested_reconnect_resumes_the_session(self):
        ch = _make_channel()

        def first(app):
            yield _HELLO
            yield _ready("s1")
            yield _RECONNECT

        def second(app):
            yield _HELLO
            ch._stop_event.set()

        apps = self._run(ch, [first, second])

        self.assertEqual(len(apps), 2, "the bot must come back after OP_RECONNECT")
        resume = apps[1].sent[0]
        self.assertEqual(resume["op"], 6)
        self.assertEqual(resume["d"]["session_id"], "s1")

    def test_a_dropped_session_reconnects_even_if_the_gateway_blips(self):
        ch = _make_channel()

        def first(app):
            yield _HELLO
            yield _ready("s1")

        def second(app):
            ch._stop_event.set()
            yield _HELLO

        apps = self._run(ch, [first, second],
                         urls=["wss://example/ws", "", "wss://example/ws"])

        self.assertEqual(len(apps), 2, "a failed gateway lookup must be retried")

    def test_a_superseded_session_does_not_reconnect(self):
        """A restart bumps the generation; the old loop must not open another socket."""
        ch = _make_channel()

        def first(app):
            yield _HELLO
            ch._generation += 1

        apps = self._run(ch, [first])

        self.assertEqual(len(apps), 1)


class HeartbeatWatchdogTest(unittest.TestCase):
    """A silently-dead connection (no heartbeat ACKs) must force a reconnect.

    ping_interval alone can miss an application-layer stall where the socket is
    up but the gateway has gone quiet, so the heartbeat loop watches ACK
    freshness and closes the socket when it goes stale, ending the session so
    the reconnect loop opens a new one.
    """

    def test_missing_acks_force_the_socket_closed(self):
        ch = _make_channel()
        ch._connected = True
        ch._last_seq = 5
        ws = MagicMock()
        ch._ws = ws
        ch._heartbeat_thread = None

        # Real Event so the loop's is_set() gates behave normally; we stop it
        # from the fake wait() after the first tick to keep the test bounded.
        ch._stop_event = threading.Event()

        # ACK clock is far in the past -> the very first check sees a stall.
        with patch("channel.qq.qq_channel.time.monotonic", return_value=10_000.0):
            def fake_wait(_):
                # Pretend a full interval elapsed while the gateway stayed silent.
                ch._last_heartbeat_ack = 0.0
                return False
            ch._stop_event = MagicMock()
            ch._stop_event.is_set.return_value = False
            ch._stop_event.wait.side_effect = fake_wait

            ch._start_heartbeat(1000)
            ch._heartbeat_thread.join(timeout=2)

        ws.close.assert_called_once()

    def test_fresh_acks_keep_the_connection(self):
        ch = _make_channel()
        ch._connected = True
        ch._last_seq = 5
        ws = MagicMock()
        ch._ws = ws
        ch._heartbeat_thread = None

        calls = {"n": 0}

        with patch("channel.qq.qq_channel.time.monotonic", return_value=10_000.0):
            def fake_wait(_):
                # ACK stays fresh (== now); loop should not close, and we stop
                # after two ticks so the test terminates.
                ch._last_heartbeat_ack = 10_000.0
                calls["n"] += 1
                if calls["n"] >= 2:
                    ch._connected = False
                return False
            ch._stop_event = MagicMock()
            ch._stop_event.is_set.return_value = False
            ch._stop_event.wait.side_effect = fake_wait

            ch._start_heartbeat(1000)
            ch._heartbeat_thread.join(timeout=2)

        ws.close.assert_not_called()


class HeartbeatClockJumpTest(unittest.TestCase):
    """The ACK timeout is a duration: a wall-clock step must not count as silence."""

    def test_wall_clock_jump_does_not_close_a_healthy_socket(self):
        ch = _make_channel()
        ch._connected = True
        ch._last_seq = 5
        ws = MagicMock()
        ch._ws = ws
        ch._heartbeat_thread = None

        clock = {"now": 10_000.0}

        def wall_time():
            clock["now"] += 3_600.0
            return clock["now"]

        ticks = {"n": 0}

        def fake_wait(_):
            ticks["n"] += 1
            if ticks["n"] >= 3:
                ch._connected = False
            return False

        ch._stop_event = MagicMock()
        ch._stop_event.is_set.return_value = False
        ch._stop_event.wait.side_effect = fake_wait

        # Only the wall clock jumps; the monotonic clock stays at a steady value.
        with patch("channel.qq.qq_channel.time.time", side_effect=wall_time), \
                patch("channel.qq.qq_channel.time.monotonic", return_value=10_000.0):
            ch._start_heartbeat(1000)
            ch._heartbeat_thread.join(timeout=2)

        ws.close.assert_not_called()


class ApiErrorReportingTest(unittest.TestCase):

    def test_a_refused_token_keeps_its_reason(self):
        ch = _make_channel()
        ch._access_token = ""
        ch._token_expires_at = 0
        ch.app_id, ch.app_secret = "id", "secret"
        resp = MagicMock(status_code=200, text='{"code":10004,"message":"机器人不存在"}')
        resp.json.return_value = {"code": 10004, "message": "机器人不存在"}

        with patch("channel.qq.qq_channel.requests.post", return_value=resp):
            ch._refresh_access_token()

        self.assertIn("机器人不存在", ch._last_api_error)
        self.assertEqual(ch._access_token, "")

    def test_a_refused_token_does_not_block_the_next_retry(self):
        """The expiry must stay put, or a hiccup silences the channel for 2h."""
        ch = _make_channel()
        ch._token_expires_at = 0
        ch.app_id, ch.app_secret = "id", "secret"
        resp = MagicMock(status_code=200, text='{"code":100007,"message":"appid invalid"}')
        resp.json.return_value = {"code": 100007}

        with patch("channel.qq.qq_channel.requests.post", return_value=resp):
            ch._refresh_access_token()

        self.assertEqual(ch._token_expires_at, 0)

    def test_a_rejected_gateway_keeps_the_platform_body(self):
        ch = _make_channel()
        body = '{"message":"ip not in whitelist","code":11298,"trace_id":"abc"}'
        resp = MagicMock(status_code=400, text=body)

        with patch("channel.qq.qq_channel.requests.get", return_value=resp):
            url = ch._get_ws_url()

        self.assertEqual(url, "")
        self.assertIn("11298", ch._last_api_error)
        self.assertIn("400", ch._last_api_error)


class GroupSessionTest(unittest.TestCase):
    """A QQ group shares one session only when the config asks for it.

    ``group_shared_session`` is documented in ``config.py`` ("When False each
    user has an independent session in the group") and honoured by every other
    group-capable channel: the base ``chat_channel``, dingtalk, discord,
    feishu, slack, telegram and wecom_bot. QQ keyed a group on the group id
    unconditionally, so the setting did nothing here -- including its shipped
    default of False.
    """

    @staticmethod
    def _msg(from_user_id="member-1", other_user_id="group-9", is_group=True):
        return SimpleNamespace(
            from_user_id=from_user_id, other_user_id=other_user_id, is_group=is_group
        )

    def _id_for(self, is_group, shared):
        from config import conf

        ch = _make_channel()
        with patch.dict(conf(), {"group_shared_session": shared}):
            return ch._compute_session_id(self._msg(is_group=is_group), is_group)

    def test_a_group_is_per_member_when_sharing_is_off(self):
        self.assertEqual(self._id_for(True, False), "member-1:group-9")

    def test_a_group_is_shared_when_the_config_asks_for_it(self):
        self.assertEqual(self._id_for(True, True), "group-9")

    def test_a_private_message_ignores_the_setting(self):
        self.assertEqual(self._id_for(False, True), "member-1")
        self.assertEqual(self._id_for(False, False), "member-1")

    def test_compose_context_applies_the_same_rule(self):
        """The context the agent runs on must not disagree with the message key."""
        from config import conf
        from bridge.context import ContextType

        ch = _make_channel()
        ch.channel_type = "qq"
        with patch.dict(conf(), {"group_shared_session": False}):
            context = ch._compose_context(
                ContextType.TEXT, "hi", isgroup=True, msg=self._msg()
            )

        self.assertEqual(context["session_id"], "member-1:group-9")
        # The reply still goes to the group, not to the member.
        self.assertEqual(context["receiver"], "group-9")


if __name__ == "__main__":
    unittest.main()
