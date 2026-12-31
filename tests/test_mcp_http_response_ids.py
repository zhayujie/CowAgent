"""Direct MCP POST replies must belong to the request that receives them."""

import io
import json
import urllib.request

import pytest

from agent.tools.mcp.mcp_client import McpClient, McpToolCallError


def _reply(rid, text):
    return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}]}}


def _client(monkeypatch, transport, body, pushed=None):
    url = "http://mcp.test"
    client = McpClient({"name": "test", "type": transport, "url": url, "timeout": 1})
    client._http_url = client._post_url = url
    client._sse_alive = client._initialized = True

    def post(request, timeout):
        if pushed:
            client._sse_deliver(json.dumps(pushed))
        response = io.BytesIO(json.dumps(body).encode())
        response.headers = {"Content-Type": "application/json"}
        response.status = 200
        return response

    monkeypatch.setattr(urllib.request, "urlopen", post)
    return client


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
def test_matching_post_body_is_returned_immediately(monkeypatch, transport):
    client = _client(monkeypatch, transport, _reply(1, "current"))
    assert client.call_tool("report", {}) == "current"


@pytest.mark.parametrize("rid", [2, "1", True, None])
def test_streamable_http_rejects_a_result_for_another_call(monkeypatch, rid):
    client = _client(monkeypatch, "streamable-http", _reply(rid, "stale"))
    with pytest.raises(McpToolCallError, match="response ID"):
        client.call_tool("report", {})


def test_streamable_http_rejects_a_result_without_an_id(monkeypatch):
    body = _reply(1, "stale")
    del body["id"]
    client = _client(monkeypatch, "streamable-http", body)
    with pytest.raises(McpToolCallError, match="response ID"):
        client.call_tool("report", {})


def test_sse_uses_the_matching_event_instead_of_a_stale_post_body(monkeypatch):
    client = _client(monkeypatch, "sse", _reply(2, "stale"), pushed=_reply(1, "current"))
    assert client.call_tool("report", {}) == "current"


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
def test_a_parse_error_with_null_id_keeps_its_message(monkeypatch, transport):
    error = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
    client = _client(monkeypatch, transport, error)
    with pytest.raises(McpToolCallError, match="Parse error"):
        client.call_tool("report", {})
