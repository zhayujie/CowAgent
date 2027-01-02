"""Empty-string pagination cursors are valid and must be followed."""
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
    elif method == 'tools/list':
        params = request.get('params') or {}
        if 'cursor' not in params:
            result = {'tools': [{'name': 'first'}], 'nextCursor': ''}
        elif params.get('cursor') == '':
            result = {'tools': [{'name': 'second'}]}
        else:
            result = {'tools': []}
    else:
        result = {}
    print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result}), flush=True)
"""


@contextmanager
def native_client(tmp_path):
    script = tmp_path / "server.py"
    script.write_text("import json,sys\n" + _SERVER, encoding="utf-8")
    client = McpClient({"name": "fixture", "type": "stdio", "command": sys.executable, "args": [str(script)], "timeout": 3})
    assert client.initialize()
    try:
        yield client
    finally:
        client.shutdown()


def test_empty_string_cursor_fetches_the_next_page(tmp_path):
    with native_client(tmp_path) as client:
        assert [tool["name"] for tool in client.list_tools()] == ["first", "second"]
