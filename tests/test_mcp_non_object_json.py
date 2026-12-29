"""Non-object JSON payloads on stdio or Streamable HTTP SSE are skipped safely.

``json.loads`` accepts scalars (``null``, ``123``, ``true``, ``"ready"``) and
arrays (``["id"]``). Without an ``isinstance(..., dict)`` check, ``"id" not in
msg`` raises ``TypeError`` on scalars and ``msg.get(...)`` raises
``AttributeError`` on strings or lists.
"""

import queue

import pytest

from agent.tools.mcp.mcp_client import McpClient


@pytest.mark.parametrize(
    "noise",
    [
        b"data: null\n",
        b"data: 123\n",
        b"data: true\n",
        b'data: "ping"\n',
        b'data: "id"\n',
        b'data: ["id"]\n',
    ],
)
def test_streamable_http_sse_skips_non_object_json(noise):
    client = McpClient({"name": "t", "type": "streamable-http", "url": "http://mcp.test", "timeout": 5})
    stream = [
        noise,
        b"\n",
        b'data: {"jsonrpc": "2.0", "id": 7, "result": "ok"}\n',
        b"\n",
    ]
    assert client._read_sse_response(iter(stream), 7)["result"] == "ok"


@pytest.mark.parametrize(
    "noise",
    [
        "null\n",
        "123\n",
        "true\n",
        '"ready"\n',
        '"id"\n',
        '["id"]\n',
    ],
)
def test_stdio_skips_non_object_json_lines(noise):
    client = McpClient({"name": "t", "type": "stdio", "command": "echo", "timeout": 5})
    client._read_queue = queue.Queue()
    client._read_queue.put(noise)
    client._read_queue.put('{"jsonrpc": "2.0", "id": 7, "result": "ok"}\n')

    class _DummyStdin:
        def write(self, _data):
            pass

        def flush(self):
            pass

    class _DummyProc:
        stdin = _DummyStdin()

        def poll(self):
            return None

    client._proc = _DummyProc()
    reply = client._stdio_send({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {}})
    assert reply["result"] == "ok"
