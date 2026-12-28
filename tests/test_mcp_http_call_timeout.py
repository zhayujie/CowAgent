"""A tool call over HTTP gets its server's whole timeout, not a fixed 30 seconds."""

import json
import urllib.request
from email.message import Message
from types import SimpleNamespace

import pytest

from agent.tools.mcp import mcp_client
from agent.tools.mcp.mcp_client import McpClient, McpToolCallError


class _Reply:
    """A urlopen() result whose body is produced by an iterator."""

    status = 200

    def __init__(self, content_type, chunks):
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self._chunks = chunks

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def __iter__(self):
        return self._chunks

    def read(self, *_size):
        return b"".join(self._chunks)

    read1 = read


class _QuietServer:
    """Sends nothing for ``silence`` seconds of a simulated clock, then replies."""

    def __init__(self, style, silence):
        self.style, self.silence, self.now = style, silence, 0

    def _stay_quiet(self, timeout):
        self.now += min(self.silence, timeout)
        if self.silence > timeout:
            raise TimeoutError("timed out")

    def urlopen(self, request, timeout):
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": json.loads(request.data).get("id"),
            "result": {"content": [{"type": "text", "text": "done"}]},
        }).encode()

        def events():
            self._stay_quiet(timeout)
            yield b"data: " + body + b"\n"
            yield b"\n"

        if self.style == "event-stream":
            return _Reply("text/event-stream", events())
        self._stay_quiet(timeout)
        return _Reply("application/json", iter([body]))


@pytest.fixture(params=["json", "event-stream", "legacy-sse"])
def connect(request, monkeypatch):
    """Factory for a client and the quiet server behind it, one per reply style."""

    def build(silence, **config):
        server = _QuietServer(request.param, silence)
        monkeypatch.setattr(urllib.request, "urlopen", server.urlopen)
        monkeypatch.setattr(mcp_client, "time", SimpleNamespace(monotonic=lambda: server.now))
        transport = "sse" if request.param == "legacy-sse" else "streamable-http"
        client = McpClient({"name": "slow", "type": transport, "url": "http://mcp.test", **config})
        client._http_url = client._post_url = "http://mcp.test"
        client._sse_alive = client._initialized = True
        return client, server

    return build


@pytest.mark.parametrize("silence, config", [(90, {}), (200, {"timeout": 300})])
def test_a_slow_tool_may_use_the_whole_server_timeout(connect, silence, config):
    client, _server = connect(silence, **config)
    assert client.call_tool("report", {}) == "done"


def test_a_tool_that_outlives_the_server_timeout_is_given_up_on_then(connect):
    client, server = connect(12, timeout=5)
    with pytest.raises(McpToolCallError, match="timed out"):
        client.call_tool("report", {})
    assert server.now == 5


def test_a_silent_server_still_holds_up_the_loader_for_30s_at_most(connect):
    client, server = connect(90, timeout=300)
    assert client._handshake() is False
    assert server.now == 30


def test_list_tools_keeps_the_loader_timeout(connect):
    client, server = connect(90, timeout=300)
    assert client.list_tools() == []
    assert server.now == 30
