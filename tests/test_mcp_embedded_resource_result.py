"""MCP tool results that carry their payload in an embedded text resource."""
import sys
from contextlib import contextmanager

from agent.tools.mcp.mcp_client import McpClient

_SERVER = """for line in sys.stdin:
    request = json.loads(line)
    if 'id' not in request:
        continue
    method = request['method']
    if method == 'initialize':
        result = {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'fixture', 'version': '1'}}
    elif method == 'tools/call':
        result = call
    else:
        result = {}
    print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result}), flush=True)
"""


@contextmanager
def stdio_client(tmp_path, call_result):
    script = tmp_path / "server.py"
    script.write_text(f"import json,sys\ncall={call_result!r}\n" + _SERVER, encoding="utf-8")
    client = McpClient({"name": "fixture", "type": "stdio", "command": sys.executable, "args": [str(script)], "timeout": 3})
    assert client.initialize()
    try:
        yield client
    finally:
        client.shutdown()


def test_embedded_text_resource_is_returned(tmp_path):
    # Shape used by e.g. github-mcp-server's get_file_contents: a short status
    # line followed by the file itself as an embedded resource.
    call = {"content": [
        {"type": "text", "text": "successfully downloaded text file"},
        {"type": "resource", "resource": {"uri": "repo://o/r/README.md", "mimeType": "text/markdown", "text": "# Title\nbody"}},
    ]}
    with stdio_client(tmp_path, call) as client:
        result = client.call_tool("fixture", {})
    assert "successfully downloaded text file" in result
    assert "# Title\nbody" in result


def test_resource_only_result_is_not_empty(tmp_path):
    call = {"content": [{"type": "resource", "resource": {"uri": "file:///a.txt", "text": "hello"}}]}
    with stdio_client(tmp_path, call) as client:
        assert client.call_tool("fixture", {}) == "hello"


def test_blob_resource_is_skipped(tmp_path):
    call = {"content": [
        {"type": "text", "text": "done"},
        {"type": "resource", "resource": {"uri": "file:///a.bin", "blob": "AAEC"}},
    ]}
    with stdio_client(tmp_path, call) as client:
        assert client.call_tool("fixture", {}) == "done"
