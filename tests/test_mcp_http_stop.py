"""Exercise Stop through the tool wrapper with a real, stalled loopback POST."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent.tools.mcp.mcp_client import McpClient
from agent.tools.mcp.mcp_tool import McpTool


@pytest.mark.parametrize("style", ["json", "events", "legacy", "accepted", "ping-reply"])
def test_stop_releases_only_the_waiting_call(style):
    received = threading.Event()
    finish = threading.Event()
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if style == "ping-reply" and "method" not in message:
                received.set()
                finish.wait(5)
                return
            name = message["params"]["name"]
            calls.append(name)
            if name == "slow":
                if style in ("events", "accepted", "ping-reply"):
                    self.send_response(202 if style == "accepted" else 200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                if style == "ping-reply":
                    self.wfile.write(b'data: {"jsonrpc":"2.0","id":1,"method":"ping"}\n\n')
                    self.wfile.flush()
                    finish.wait(5)
                    return
                received.set()
                if style == "accepted":
                    return
                finish.wait(5)
            body = json.dumps({
                "id": message["id"],
                "result": {"content": [{"type": "text", "text": name}]},
            }).encode()
            try:
                if name == "slow" and style == "events":
                    self.wfile.write(b"data: " + body + b"\n\n")
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(body)
            except OSError:
                pass  # The stopped caller may already have closed its socket.

        def log_message(self, *_args):
            pass

    transport = "sse" if style in ("legacy", "accepted") else "streamable-http"
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/mcp"
        client = McpClient({"name": "local", "type": transport, "url": url})
        client._http_url = client._post_url = url
        client._sse_alive = client._initialized = True
        slow = McpTool(client, {"name": "slow"}, "local")
        slow.cancel_event = threading.Event()
        results = []
        listener = threading.Thread(target=server.serve_forever, args=(0.02,))
        runner = threading.Thread(target=lambda: results.append(slow.execute({})))
        listener.start()
        runner.start()
        try:
            assert received.wait(3)
            slow.cancel_event.set()
            runner.join(1)
            assert not runner.is_alive()
            assert results[0].status == "error"
            assert "cancel" in results[0].result.lower()
            assert not client._sse_pending
            assert client.call_tool("next", {}) == "next"
            assert calls == ["slow", "next"]
        finally:
            finish.set()
            client.shutdown()
            server.shutdown()
            listener.join()
            runner.join(3)


def test_two_sessions_do_not_overwrite_the_same_tools_stop_signal():
    from agent.protocol.agent_stream import AgentStreamExecutor

    both_entered = threading.Barrier(2, timeout=3)
    release = threading.Event()

    class SharedTool(McpTool):
        def execute(self, params):
            both_entered.wait()
            try:
                return super().execute(params)
            finally:
                release.set()

    class Server:
        transport = "streamable-http"

        def call_tool(self, name, arguments):
            assert release.wait(2)
            return "ok"

    tool = SharedTool(Server(), {"name": "report"}, "local")
    results = {}

    def run(label, stopped):
        signal = threading.Event()
        if stopped:
            signal.set()
        executor = AgentStreamExecutor(
            agent=None, model=None, system_prompt="", tools=[tool], cancel_event=signal,
        )
        results[label] = executor._execute_tool({"id": label, "name": "report", "arguments": {}})

    # Both executors have assigned their own signal before either reads it.
    first = threading.Thread(target=run, args=("A", True))
    first.start()
    run("B", False)
    first.join(4)
    assert not first.is_alive()
    assert results["A"]["status"] == "error"
    assert "cancel" in results["A"]["result"].lower()
    assert results["B"]["result"] == "ok"


def test_stop_wins_over_a_reply_already_in_flight():
    stop = threading.Event()

    class Server:
        transport = "streamable-http"

        def call_tool(self, name, arguments):
            stop.set()
            return "late"

    tool = McpTool(Server(), {"name": "report"}, "local")
    tool.cancel_event = stop
    result = tool.execute({})
    assert result.status == "error"
    assert "cancel" in result.result.lower()


def test_watcher_thread_is_daemon():
    from agent.tools.mcp.http_call import interruptible_post

    stop = threading.Event()
    with interruptible_post(stop):
        watchers = [t for t in threading.enumerate() if t.name == "mcp-post-stop"]
        assert watchers
        assert all(t.daemon for t in watchers)


def test_stop_skips_oauth_recovery_after_401(monkeypatch):
    import urllib.error
    from email.message import Message
    from io import BytesIO

    from agent.tools.mcp import http_call

    stop = threading.Event()
    client = McpClient({"name": "auth", "type": "streamable-http", "url": "http://mcp.test"})
    client._http_url = "http://mcp.test"
    client._initialized = True

    oauth_called = []

    class FakeOAuth:
        def get_valid_access_token(self):
            return "stale"

        def refresh(self):
            oauth_called.append("refresh")
            return True

    client._oauth = FakeOAuth()
    monkeypatch.setattr(client, "_begin_oauth", lambda *_a, **_k: oauth_called.append("begin"))

    def fake_open_post(_client, req, _message):
        stop.set()
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", Message(), BytesIO(b""))

    monkeypatch.setattr("agent.tools.mcp.mcp_client.open_post", fake_open_post)
    tool = McpTool(client, {"name": "report"}, "auth")
    tool.cancel_event = stop

    result = tool.execute({})
    assert result.status == "error"
    assert "cancel" in result.result.lower()
    assert oauth_called == []
    assert http_call._current.get() is None
