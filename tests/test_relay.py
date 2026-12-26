# encoding:utf-8
"""Reaching an instance through a relay, over real sockets.

The console here is a small WSGI-like stand-in, or the real request helpers
where what matters is how the console judges a relayed request.
"""

import asyncio
import hashlib
import http.client
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import config
from common.relay import protocol
from common.relay.client import RelayClient
from common.relay.server import RelayServer

KEY = "relay-key-for-tests-0123456789"
SECRET = "s" * 64


class Console(BaseHTTPRequestHandler):
    """Answers with what reached it, plus a few special paths."""

    protocol_version = "HTTP/1.1"
    released = threading.Event()
    hung_up = threading.Event()
    cut_upload = threading.Event()

    def log_message(self, *args):
        pass

    def _reply(self, body, status=200, headers=()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        digest, left = hashlib.sha256(), length
        while left:
            chunk = self.rfile.read(min(65536, left))
            if not chunk:
                self.cut_upload.set()
                self.close_connection = True
                return
            digest.update(chunk)
            left -= len(chunk)
        if self.path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self._chunk(b"data: 1\n\n")
            self.released.wait(10)
            self._chunk(b"data: 2\n\n")
            self._chunk(b"")
        elif self.path == "/endless":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                while True:
                    self._chunk(b"x" * 65536)
            except OSError:
                self.hung_up.set()
        elif self.path == "/cut":
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"partial")
            self.close_connection = True
        elif self.path == "/big":
            self._reply(b"0123456789abcdef" * 512 * 1024)
        elif self.path == "/redirect":
            self._reply(b"", 302, [("Location", "/elsewhere"), ("Set-Cookie", "session=1")])
        else:
            self._reply(json.dumps({
                "method": self.command, "path": self.path, "length": length, "sha256": digest.hexdigest(),
                "headers": [[k.lower(), v] for k, v in self.headers.items()],
            }).encode())

    def _chunk(self, data):
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
        self.wfile.flush()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _handle


class RelayThread:
    def __init__(self, port=0, **kwargs):
        self.loop = asyncio.new_event_loop()
        self.server = RelayServer(KEY, **kwargs)
        self.port = port
        ready = threading.Event()

        async def start():
            from aiohttp import web

            self.runner = self.server.runner()
            await self.runner.setup()
            site = web.TCPSite(self.runner, "127.0.0.1", self.port)
            await site.start()
            self.port = site._server.sockets[0].getsockname()[1]

        def run():
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(start())
            ready.set()
            self.loop.run_forever()

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        assert ready.wait(10)
        self.url = f"http://127.0.0.1:{self.port}"

    def stop(self):
        asyncio.run_coroutine_threadsafe(self.runner.cleanup(), self.loop).result(30)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)
        self.loop.close()


def wait_until(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def console():
    Console.released.clear()
    Console.hung_up.clear()
    Console.cut_upload.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Console)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    Console.released.set()
    server.shutdown()
    server.server_close()


@pytest.fixture
def relay():
    r = RelayThread()
    yield r
    r.stop()


@pytest.fixture
def connect(console):
    clients = []

    def go(relay_url, key=KEY, secret=SECRET, local=None, allowed=lambda: True, wait=True):
        client = RelayClient(relay_url, key, secret, local or (lambda: console), allowed)
        clients.append(client)
        client.start()
        if wait:
            assert wait_until(lambda: client.connected)
        return client

    yield go
    for client in clients:
        client.stop()


def call(relay, path, method="GET", body=None, headers=None, route=None, read=True):
    conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=15)
    conn.request(method, f"/i/{route or protocol.route_of(SECRET)}{path}", body=body, headers=headers or {})
    res = conn.getresponse()
    return (res, res.read()) if read else (res, conn)


def test_request_and_reply_pass_unchanged(relay, connect):
    connect(relay.url)
    body = b"\x00\x01binary" * 1000
    res, raw = call(relay, "/api/a%2Fb?x=1&y=%20z", "POST", body, {
        "Authorization": "Bearer cowd.token", "Content-Type": "application/x-thing"})
    seen = json.loads(raw)
    assert res.status == 200
    assert (seen["method"], seen["path"]) == ("POST", "/api/a%2Fb?x=1&y=%20z")
    assert (seen["length"], seen["sha256"]) == (len(body), hashlib.sha256(body).hexdigest())
    headers = dict(seen["headers"])
    assert headers["authorization"] == "Bearer cowd.token"
    assert headers["content-type"] == "application/x-thing"
    assert headers["host"] == f"127.0.0.1:{relay.port}"


def test_large_bodies_pass_whole_in_both_directions(relay, connect):
    connect(relay.url)
    body = bytes(range(256)) * 4096 * 5  # 5 MiB, several windows
    _, raw = call(relay, "/upload", "POST", body)
    assert json.loads(raw)["sha256"] == hashlib.sha256(body).hexdigest()
    _, raw = call(relay, "/big")
    assert raw == b"0123456789abcdef" * 512 * 1024


def test_events_arrive_as_they_are_sent(relay, connect):
    connect(relay.url)
    res, conn = call(relay, "/stream", read=False)
    assert res.read1() == b"data: 1\n\n"
    assert not Console.released.is_set()
    Console.released.set()
    assert b"data: 2" in res.read()
    conn.close()


def test_a_device_that_does_not_read_holds_up_nobody_else(relay, connect):
    connect(relay.url)
    sock = socket.create_connection(("127.0.0.1", relay.port))
    sock.sendall(f"GET /i/{protocol.route_of(SECRET)}/endless HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    time.sleep(0.5)
    began = time.monotonic()
    assert call(relay, "/api/health")[0].status == 200
    assert time.monotonic() - began < 5
    mux = relay.server._instances[protocol.route_of(SECRET)]
    assert wait_until(lambda: len(mux.streams) == 1)
    assert [s._unread <= protocol.WINDOW for s in mux.streams.values()] == [True]
    assert not Console.hung_up.is_set()
    # Hanging up ends the request at the console too.
    sock.close()
    assert Console.hung_up.wait(10)
    assert wait_until(lambda: not mux.streams)


def test_a_cut_off_reply_does_not_pass_for_a_whole_one(relay, connect):
    connect(relay.url)
    with pytest.raises((http.client.IncompleteRead, ConnectionError)):
        call(relay, "/cut")


def test_a_cut_off_upload_does_not_pass_for_a_whole_one(relay, connect):
    connect(relay.url)
    sock = socket.create_connection(("127.0.0.1", relay.port))
    sock.sendall(f"POST /i/{protocol.route_of(SECRET)}/upload HTTP/1.1\r\nHost: x\r\n"
                 "Content-Length: 1000\r\n\r\npartial".encode())
    time.sleep(0.3)
    sock.close()
    assert Console.cut_upload.wait(10)


def test_redirects_go_to_the_device_and_cookies_stay_out(relay, connect):
    connect(relay.url)
    res, _ = call(relay, "/redirect")
    assert (res.status, res.headers["Location"], res.headers["Set-Cookie"]) == (302, "/elsewhere", None)
    _, raw = call(relay, "/", headers={"Cookie": "cow_auth_token=other-instance"})
    assert "cookie" not in dict(json.loads(raw)["headers"])


def test_head_has_the_length_and_no_body(relay, connect):
    connect(relay.url)
    res, raw = call(relay, "/", "HEAD")
    assert res.status == 200 and int(res.headers["Content-Length"]) > 0 and raw == b""


def test_the_device_cannot_say_where_it_calls_from(relay, connect):
    connect(relay.url)
    _, raw = call(relay, "/", headers={
        "X-Real-IP": "9.9.9.9", "X-Forwarded-For": "9.9.9.9", "X_Forwarded_For": "9.9.9.9",
        "X-Cow-Local-Key": "k", "X-Cow-Desktop-Token": "t"})
    headers = json.loads(raw)["headers"]
    assert [v for k, v in headers if k in ("x-real-ip", "x-forwarded-for")] == ["127.0.0.1"] * 2
    assert not [k for k, _ in headers if k.startswith("x-cow") or "_" in k]


def test_a_relay_behind_a_proxy_passes_on_the_device_address(connect):
    relay = RelayThread(behind_proxy=True)
    try:
        client = connect(relay.url)
        _, raw = call(relay, "/", headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.9"})
        assert dict(json.loads(raw)["headers"])["x-real-ip"] == "203.0.113.9"
        client.stop()
    finally:
        relay.stop()


def test_a_relayed_request_never_counts_as_made_on_this_machine():
    from channel.web.core import _common

    class Local:
        def request(self, method, url, headers=None, **kwargs):
            self.headers = headers

    for claimed in ("127.0.0.1", "", None, "x\r\ny"):
        local = Local()
        RelayClient("http://r", KEY, SECRET, lambda: "http://127.0.0.1:1", lambda: True)._request(
            local, None, {"method": "GET", "client": claimed, "headers": [("X-Cow-Desktop-Token", "t")]}, "/")
        env = {"HTTP_" + k.upper().replace("-", "_"): v for k, v in local.headers}
        env["REMOTE_ADDR"] = "127.0.0.1"
        assert "HTTP_X_COW_DESKTOP_TOKEN" not in env
        assert not _common._is_loopback_request(env)


def test_unknown_and_disconnected_instances_are_away(relay, connect):
    res, raw = call(relay, "/", route="0" * 32)
    assert (res.status, json.loads(raw)["reason"]) == (503, "instance_unreachable")
    client = connect(relay.url)
    assert call(relay, "/")[0].status == 200
    client.stop()
    assert wait_until(lambda: call(relay, "/")[0].status == 503)


def test_a_wrong_key_is_refused(relay, connect):
    client = connect(relay.url, key="not-the-key-of-this-relay", wait=False)
    time.sleep(0.5)
    assert not client.connected and not relay.server._instances


def test_a_route_belongs_to_the_secret_it_came_from(relay, connect):
    connect(relay.url)
    connect(relay.url, secret="t" * 64, local=lambda: "http://127.0.0.1:1")
    assert call(relay, "/")[0].status == 200
    assert call(relay, "/", route=protocol.route_of("t" * 64))[0].status == 502


def test_it_connects_again_after_the_relay_restarts(connect):
    relay = RelayThread()
    client = connect(relay.url)
    relay.stop()
    assert wait_until(lambda: not client.connected)
    again = RelayThread(port=relay.port)
    try:
        assert wait_until(lambda: client.connected, 20)
        assert call(again, "/")[0].status == 200
        client.stop()
    finally:
        again.stop()


def test_stopping_the_relay_does_not_wait_for_open_connections(connect):
    relay = RelayThread()
    connect(relay.url)
    _, conn = call(relay, "/stream", read=False)
    stalled = socket.create_connection(("127.0.0.1", relay.port))
    stalled.sendall(f"GET /i/{protocol.route_of(SECRET)}/endless HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    time.sleep(0.5)
    began = time.monotonic()
    relay.stop()
    assert time.monotonic() - began < 10
    conn.close()
    stalled.close()


def test_the_newest_connection_of_an_instance_wins(relay, connect):
    old = connect(relay.url, local=lambda: "http://127.0.0.1:1")
    connect(relay.url)
    assert wait_until(lambda: not old.connected)
    assert call(relay, "/")[0].status == 200


def test_nothing_is_let_in_once_the_password_is_gone(relay, connect):
    allowed = [True]
    connect(relay.url, allowed=lambda: allowed[0])
    assert call(relay, "/")[0].status == 200
    allowed[0] = False
    res, raw = call(relay, "/")
    assert (res.status, json.loads(raw)["reason"]) == (503, "password_required")


def test_an_upload_without_a_length_is_refused(relay, connect):
    connect(relay.url)
    assert call(relay, "/", "POST", iter([b"abc"]))[0].status == 411


@pytest.mark.parametrize("message", [b"", b"\x03", b"\x03\x00\x00\x00\x01" + b"x" * (protocol.WINDOW + 1),
                                     b"\x02\x00\x00\x00\x01[]", b"\x06\x00\x00\x00\x01x"])
def test_malformed_frames_are_protocol_errors(message):
    async def run():
        mux = protocol.Mux(None)
        mux.streams[1] = protocol.Stream(mux, 1)
        with pytest.raises(protocol.ProtocolError):
            mux.receive(message)

    asyncio.run(run())


@pytest.mark.parametrize("url, ok", [
    ("https://relay.example.com", True), ("https://example.com/relay", True),
    ("http://192.168.1.5:9890", True), ("http://relay:9890", True), ("http://localhost:1", True),
    ("http://relay.example.com", False), ("http://8.8.8.8", False), ("wss://relay.example.com", False),
    ("relay.example.com", False), ("https://u:p@relay.example.com", False), ("https://r.example.com:x", False),
])
def test_relay_address_must_keep_tokens_private(url, ok):
    assert (protocol.relay_url_problem(url) == "") is ok


# ---------------------------------------------------------------------------
# How the console uses it
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(monkeypatch, tmp_path):
    from channel.web.core import _common
    from channel.web.core import relay as web_relay

    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("COW_DEPLOYMENT", raising=False)
    monkeypatch.setattr(_common, "_SECRETS", {})
    for key, value in {"relay_url": "", "relay_key": KEY, "web_password": "pw", "web_public_url": ""}.items():
        monkeypatch.setitem(config.conf(), key, value)
    yield lambda **values: [monkeypatch.setitem(config.conf(), k, v) for k, v in values.items()]
    web_relay.stop()


@pytest.mark.parametrize("values", [
    {"relay_url": ""}, {"relay_key": ""}, {"web_password": ""}, {"relay_url": "http://relay.example.com"}])
def test_the_console_stays_off_the_relay_without_safe_settings(settings, values):
    from channel.web.core import relay as web_relay

    settings(**{"relay_url": "https://relay.example.com", **values})
    web_relay.start()
    assert web_relay._client is None


def test_the_phones_own_agent_stays_off_the_relay(settings, monkeypatch):
    from channel.web.core import relay as web_relay

    monkeypatch.setenv("COW_DEPLOYMENT", "mobile")
    settings(relay_url="https://relay.example.com")
    web_relay.start()
    assert web_relay._client is None


def test_pairing_offers_the_relay_even_when_listening_locally(settings, relay, console, monkeypatch):
    from channel.web.api import devices, integrations
    from channel.web.core import relay as web_relay

    host, port = console[len("http://"):].split(":")
    monkeypatch.setattr(integrations, "_listen", {"host": host, "port": int(port), "scheme": "http"})
    assert devices.pairing_urls() == []
    settings(relay_url=relay.url + "/")
    web_relay.start()
    assert wait_until(web_relay.public_url)
    url = web_relay.public_url()
    assert devices.pairing_urls() == [url]
    assert integrations._state()["relay_url"] == url
    # Asked for by a device on the relay: its bare origin leads nowhere.
    assert devices.pairing_urls(url) == [url]
    settings(web_public_url="https://agent.example.com")
    assert devices.pairing_urls("http://10.0.0.5:9899") == [
        "https://agent.example.com", url, "http://10.0.0.5:9899"]
    route = url.rsplit("/", 1)[1]
    assert call(relay, "/", route=route)[0].status == 200
    web_relay.stop()
    assert web_relay.public_url() == ""
    # The same address after a restart, or paired devices would lose it.
    web_relay.start()
    assert wait_until(web_relay.public_url)
    assert web_relay.public_url() == url


def test_a_device_pairs_and_works_through_the_relay(settings, relay, monkeypatch):
    """The whole way, with the real console behind the relay."""
    import web

    from channel.web.api import integrations
    from channel.web.core import devices, pairing
    from channel.web.core import relay as web_relay
    from channel.web.core.request_guard import guard_requests
    from channel.web.web_channel import build_app

    monkeypatch.setattr(devices, "_cache", None)
    monkeypatch.setattr(devices, "_active", {})
    pairing.reset()
    server = web.httpserver.WSGIServer(("127.0.0.1", 0), guard_requests(build_app().wsgifunc()))
    server.prepare()
    threading.Thread(target=server.serve, daemon=True).start()
    try:
        monkeypatch.setattr(integrations, "_listen",
                            {"host": "127.0.0.1", "port": server.bind_addr[1], "scheme": "http"})
        settings(relay_url=relay.url)
        web_relay.start()
        assert wait_until(web_relay.public_url)
        route = web_relay.public_url().rsplit("/", 1)[1]

        def ask(path, body=None, token=""):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            res, raw = call(relay, path, "POST" if body is not None else "GET",
                            json.dumps(body) if body is not None else None, headers, route)
            return res.status, json.loads(raw)

        assert ask("/.well-known/cowagent")[1]["type"] == "instance"
        assert ask("/api/devices")[0] == 401
        assert ask("/auth/pair", {"code": "WRONGCODE"})[1]["reason"] == "invalid_code"
        paired = ask("/auth/pair", {"code": pairing.create().code, "device": {"name": "Phone", "platform": "ios"}})[1]
        assert paired["status"] == "success"
        status, listed = ask("/api/devices", token=paired["token"])
        assert status == 200 and [d["name"] for d in listed["devices"]] == ["Phone"]
        code = ask("/api/pairing", {"base_url": web_relay.public_url()}, paired["token"])[1]
        assert code["urls"] == [web_relay.public_url()]
    finally:
        web_relay.stop()
        server.stop()
        pairing.reset()


def test_the_command_needs_a_real_key(monkeypatch):
    from click.testing import CliRunner

    from cli.cli import main

    monkeypatch.delenv("COW_RELAY_KEY", raising=False)
    for args in (["relay"], ["relay", "--key", "short"]):
        result = CliRunner().invoke(main, args)
        assert result.exit_code == 1 and "COW_RELAY_KEY=" in result.output
