"""CowAgent's memory and knowledge search, served to external engines over MCP.

One loopback endpoint speaks MCP's streamable HTTP transport (JSON responses,
no server-initiated stream) for every running session. Each session is
handed its own bearer token, which is also what decides whose data a call
reads: the memory and knowledge the Agent shares. Every tool
only reads. Requests a browser could make (an
``Origin`` header, a ``Host`` other than loopback) are refused before the
token is looked at.
"""

from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional, Tuple

from common.log import logger

SERVER_NAME = "cowagent"
TOOL_NAMES = ("memory_search", "memory_get")
_PATH = "/mcp"
_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_MAX_BODY = 1 << 20
_MAX_CONCURRENT = 8
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def _host_name(header: str) -> str:
    header = (header or "").strip().lower()
    if header.startswith("["):
        return header.split("]", 1)[0] + "]"
    return header.rsplit(":", 1)[0]


def _tools(workspace: str) -> list:
    from agent.external.assets import memory_manager
    from agent.tools import MemoryGetTool, MemorySearchTool

    manager = memory_manager(workspace)
    if manager is None:
        return []
    return [MemorySearchTool(manager), MemoryGetTool(manager)]


def reported_names() -> list:
    """How agents name these tools in their permission requests."""
    return [form.format(server=SERVER_NAME, tool=tool)
            for tool in TOOL_NAMES
            for form in ("mcp__{server}__{tool}", "{server}__{tool}", "{server}.{tool}", "{server}/{tool}")]


def _result(tool_result) -> dict:
    result = getattr(tool_result, "result", tool_result)
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    return {"content": [{"type": "text", "text": text}],
            "isError": getattr(tool_result, "status", "success") != "success"}


class ToolBridge:
    def __init__(self):
        self._grants: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._server: Optional[ThreadingHTTPServer] = None
        self.slots = threading.BoundedSemaphore(_MAX_CONCURRENT)

    # ---- grants ---------------------------------------------------------

    def grant(self, workspace: str) -> Optional[Tuple[dict, str]]:
        """An ACP ``McpServerHttp`` entry for one session and its token, or None."""
        if not workspace:
            return None
        port = self._ensure_server()
        if port is None:
            return None
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._grants[token] = workspace
        entry = {
            "type": "http",
            "name": SERVER_NAME,
            "url": f"http://127.0.0.1:{port}{_PATH}",
            "headers": [{"name": "Authorization", "value": f"Bearer {token}"}],
        }
        return entry, token

    def revoke(self, token: Optional[str]) -> None:
        if token:
            with self._lock:
                self._grants.pop(token, None)

    def workspace_for(self, header: str) -> Optional[str]:
        scheme, _, token = (header or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None
        with self._lock:
            return self._grants.get(token.strip())

    # ---- server ---------------------------------------------------------

    def _ensure_server(self) -> Optional[int]:
        with self._lock:
            if self._server is None:
                try:
                    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(self))
                except OSError as e:
                    logger.warning(f"[ExternalAgent] tool endpoint unavailable: {e}")
                    return None
                server.daemon_threads = True
                threading.Thread(target=server.serve_forever, name="ext-agent-tools", daemon=True).start()
                self._server = server
                logger.info(f"[ExternalAgent] tool endpoint on 127.0.0.1:{server.server_address[1]}")
            return self._server.server_address[1]

    def close(self) -> None:
        with self._lock:
            server, self._server = self._server, None
            self._grants.clear()
        if server is not None:
            server.shutdown()
            server.server_close()

    # ---- MCP ------------------------------------------------------------

    def handle(self, workspace: str, message: dict) -> Optional[dict]:
        """The JSON-RPC response to one message, or None for a notification."""
        method = message.get("method")
        if "id" not in message or not isinstance(method, str):
            return None
        try:
            return {"jsonrpc": "2.0", "id": message["id"], "result": self._call(workspace, method,
                                                                               message.get("params") or {})}
        except LookupError as e:
            return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": str(e)}}
        except Exception as e:
            logger.warning(f"[ExternalAgent] tool call failed: {e}")
            return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32603, "message": str(e)}}

    def _call(self, workspace: str, method: str, params: dict) -> dict:
        if method == "initialize":
            asked = params.get("protocolVersion")
            return {
                "protocolVersion": asked if asked in _PROTOCOL_VERSIONS else _PROTOCOL_VERSIONS[1],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": "1"},
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [{"name": t.name, "description": t.description, "inputSchema": t.params}
                              for t in _tools(workspace)]}
        if method == "tools/call":
            name = params.get("name")
            tool = next((t for t in _tools(workspace) if t.name == name), None)
            if tool is None:
                return {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}
            args = params.get("arguments")
            return _result(tool.execute_tool(args if isinstance(args, dict) else {}))
        raise LookupError(f"method not supported: {method}")


def _handler_for(bridge: ToolBridge):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            return

        def _send(self, status: int, body: Optional[object] = None) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
            self.send_response(status)
            if body is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)

        def do_POST(self):
            if self.path.split("?")[0] != _PATH:
                return self._send(404)
            if self.headers.get("Origin") is not None or _host_name(self.headers.get("Host")) not in _LOOPBACK_HOSTS:
                return self._send(403)
            if not bridge.slots.acquire(blocking=False):
                return self._send(503)
            try:
                self._post()
            finally:
                bridge.slots.release()

        def _post(self):
            workspace = bridge.workspace_for(self.headers.get("Authorization", ""))
            if workspace is None:
                return self._send(401)
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > _MAX_BODY:
                return self._send(400)
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                return self._send(400, {"jsonrpc": "2.0", "id": None,
                                        "error": {"code": -32700, "message": "parse error"}})
            messages = payload if isinstance(payload, list) else [payload]
            replies = [r for r in (bridge.handle(workspace, m) for m in messages if isinstance(m, dict)) if r]
            if not replies:
                return self._send(202)
            self._send(200, replies if isinstance(payload, list) else replies[0])

        def do_GET(self):
            self._send(405)

        def do_DELETE(self):
            self._send(405)

    return Handler


_bridge: Optional[ToolBridge] = None
_bridge_lock = threading.Lock()


def bridge() -> ToolBridge:
    global _bridge
    with _bridge_lock:
        if _bridge is None:
            _bridge = ToolBridge()
        return _bridge
