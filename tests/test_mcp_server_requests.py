"""A request from the MCP server is never taken for the response to ours.

JSON-RPC ids are numbered by each sender, so a server-to-client request (for
example ``ping``) can carry the same id as the client's pending request.
"""

import json
import sys
import textwrap

import pytest

from agent.tools.mcp.mcp_client import McpClient

# Before answering tools/call, the server sends a request that reuses the id
# of the call, then records whatever the client answered it with.
_FAKE_SERVER = textwrap.dedent(
    """
    import json, sys

    def send(msg):
        print(json.dumps(msg), flush=True)

    answers = []
    for line in sys.stdin:
        msg = json.loads(line)
        if "method" not in msg:
            answers.append(msg)  # the client's reply to our request
            continue
        if "id" not in msg:
            continue
        method = msg["method"]
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {
                "protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake", "version": "0"}}})
        elif method == "tools/call":
            ask = msg["params"]["arguments"].get("ask", "ping")
            send({"jsonrpc": "2.0", "id": msg["id"], "method": ask})
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {
                "content": [{"type": "text", "text": "REAL RESULT"}]}})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [{
                "name": "answers", "description": json.dumps(answers),
                "inputSchema": {"type": "object"}}]}})
    """
)


@pytest.fixture
def client(tmp_path):
    script = tmp_path / "fake_server.py"
    script.write_text(_FAKE_SERVER, encoding="utf-8")
    client = McpClient({
        "name": "fake", "type": "stdio", "command": sys.executable,
        "args": [str(script)], "timeout": 10,
    })
    assert client.initialize()
    yield client
    client.shutdown()


def _answers(client):
    tools = client.list_tools()
    return json.loads(tools[0]["description"])


def test_server_ping_with_the_same_id_is_not_the_response(client):
    assert client.call_tool("echo", {"ask": "ping"}) == "REAL RESULT"
    # A later call still lines up with its own response.
    assert client.call_tool("echo", {"ask": "ping"}) == "REAL RESULT"


def test_server_ping_is_answered(client):
    client.call_tool("echo", {"ask": "ping"})
    answers = _answers(client)
    assert len(answers) == 1
    assert answers[0]["result"] == {}
    assert "error" not in answers[0]


def test_unsupported_server_request_gets_method_not_found(client):
    assert client.call_tool("echo", {"ask": "sampling/createMessage"}) == "REAL RESULT"
    answers = _answers(client)
    assert answers[0]["error"]["code"] == -32601


def test_streamable_http_skips_a_server_request_with_the_same_id():
    http = McpClient({"name": "t", "type": "streamable-http", "url": "http://mcp.test", "timeout": 5})
    stream = [
        b'data: {"jsonrpc": "2.0", "id": 7, "method": "ping"}\n', b"\n",
        b'data: {"jsonrpc": "2.0", "id": 7, "result": "ok"}\n', b"\n",
    ]
    assert http._read_sse_response(iter(stream), 7)["result"] == "ok"


@pytest.mark.parametrize("reject", [False, True])
def test_streamable_http_answers_server_requests_on_the_original_session(monkeypatch, reject):
    import io
    import urllib.error
    import urllib.request

    url = "http://mcp.test/mcp"
    http = McpClient({"name": "t", "type": "streamable-http", "url": url, "timeout": 5})
    http._initialized = True
    http._http_url = url
    http._http_session_id = "first"
    http._http_protocol_version = "2025-06-18"
    posts = []

    def post(req, timeout):
        message = json.loads(req.data)
        if message.get("method") == "tools/call":
            # Another call on this shared client replaces the session mid-stream.
            http._http_session_id = "second"
            response = io.BytesIO(
                b'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
                b'data: {"jsonrpc":"2.0","id":1,"method":"ping"}\n\n'
                b'data: {"jsonrpc":"2.0","id":"server","method":"roots/list"}\n\n'
                b'data: {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"done"}]}}\n\n'
            )
            response.status = 200
            response.headers = {"Content-Type": "text/event-stream"}
            return response
        assert req.full_url == url and req.get_method() == "POST"
        assert req.get_header("Mcp-session-id") == "first"
        assert req.get_header("Mcp-protocol-version") == "2025-06-18"
        assert 0 < timeout <= 5
        posts.append(message)
        if reject:
            raise urllib.error.HTTPError(url, 405, "Method Not Allowed", {}, io.BytesIO())
        accepted = io.BytesIO()
        accepted.status = 202
        return accepted

    monkeypatch.setattr(urllib.request, "urlopen", post)
    assert http.call_tool("report", {}) == "done"
    assert len(posts) == 2
    assert posts[0] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert posts[1]["id"] == "server" and posts[1]["error"]["code"] == -32601
