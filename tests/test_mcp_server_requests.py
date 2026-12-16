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
