"""
MCP (Model Context Protocol) client module.

Implements JSON-RPC 2.0 over stdio, SSE and Streamable HTTP transports
without any external MCP SDK dependency.
"""

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import urllib.error
from typing import Optional

from agent.tools.mcp.http_call import check_stopped, open_post, post_reply, wait_for_event
from common.log import logger
from common.deployment import is_desktop, is_mobile


# System env vars a stdio MCP subprocess legitimately needs to run
# (node/python/npx toolchains). Everything else is dropped by default so
# API keys living in the agent's own environment don't leak into servers.
_STDIO_ENV_PASSTHROUGH = (
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE",
    "TERM", "TZ", "TMPDIR", "NODE_PATH", "NVM_DIR", "PYTHONPATH", "PYTHONHOME",
    # Package mirrors, so npx / uvx can fetch the server where the default
    # registries are slow or blocked.
    "NPM_CONFIG_REGISTRY", "npm_config_registry", "PIP_INDEX_URL",
    "PIP_EXTRA_INDEX_URL", "UV_INDEX_URL", "UV_DEFAULT_INDEX",
    # Windows essentials
    "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "APPDATA",
    "LOCALAPPDATA", "USERPROFILE", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "PROGRAMDATA", "TEMP", "TMP", "HOMEDRIVE", "HOMEPATH",
)
# Sensitive name patterns never forwarded, even under inherit_full_env.
_STDIO_ENV_SENSITIVE = ("_KEY", "_SECRET", "_TOKEN", "_PASSWORD", "_PASSWD", "_CREDENTIAL")

# Total time budget for reading the 'endpoint' event off a new SSE stream.
# urlopen()'s timeout only bounds a single socket read and every arriving byte
# resets it, so a server that holds the stream warm with keepalive comments
# (": keepalive", which servers send every few seconds) would keep the
# discovery loop alive forever. Because the loader walks its servers serially on
# one background thread, that stalls every server queued behind it: they stay
# "pending" and their tools are silently missing. Kept at the 10s this call
# already used for connecting, since the endpoint event is due immediately.
_SSE_DISCOVERY_TIMEOUT = 10

# Ceiling on a POSTed SSE response body. The server may hold the stream open,
# so it is read in bounded chunks against self._timeout.
_SSE_RESPONSE_MAX_BYTES = 32 * 1024 * 1024

# Per-read socket timeout on an established SSE stream. Servers send events
# only when there is something to say, so the stream may sit idle far longer
# than the connect timeout; a stream that does time out is reopened on the
# next request.
_SSE_IDLE_TIMEOUT = 300

# Statuses a server that only speaks the older HTTP+SSE transport answers a
# streamable-http POST with; the spec's backwards-compatibility rule is to
# retry with a GET that opens an SSE stream.
_STREAMABLE_FALLBACK_STATUSES = (400, 404, 405)

_SSE_CLOSED = object()


# Optional callback invoked after an OAuth authorization completes, so the
# tool manager can bring the newly-authorized server online. Signature:
# reload_fn(server_name: str) -> None. Installed by the tool manager.
_reload_callback = None


def set_reload_callback(fn) -> None:
    """Register a callback fired after a server's OAuth flow succeeds."""
    global _reload_callback
    _reload_callback = fn


def notify_server_authorized(server_name: str) -> None:
    """Called by the web callback once tokens are stored for a server."""
    fn = _reload_callback
    if fn is None:
        logger.debug(f"[MCP:{server_name}] Authorized but no reload callback registered")
        return
    try:
        fn(server_name)
    except Exception as e:
        logger.warning(f"[MCP:{server_name}] reload callback failed: {e}")


def _oauth_redirect_uri() -> str:
    """Build the OAuth redirect URI served by the web console callback.

    Priority: explicit mcp_oauth_redirect_base config, otherwise the local
    web console address (127.0.0.1:<web_port>). Both point at the shared
    /mcp/oauth/callback route.
    """
    try:
        from config import conf
        base = (conf().get("mcp_oauth_redirect_base") or "").strip().rstrip("/")
        if not base:
            port = int(os.environ.get("COW_WEB_PORT") or conf().get("web_port", 9899))
            base = f"http://127.0.0.1:{port}"
    except Exception:
        base = "http://127.0.0.1:9899"
    return f"{base}/mcp/oauth/callback"


class McpToolCallError(RuntimeError):
    """An MCP tool call failed, rather than returning successful text."""


class McpToolExecutionError(McpToolCallError):
    """The server executed the tool and reported a failed result."""


class McpHttpStatusError(IOError):
    """A remote MCP endpoint answered with a non-success HTTP status."""

    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


def _matches_post_id(reply: dict, expected_id) -> bool:
    """Check a JSON-RPC reply returned directly in the HTTP POST body."""
    rid = reply.get("id")
    if rid is None:
        # A server that could not parse the request can report an error with a null ID.
        return "result" not in reply and bool(reply.get("error"))
    # In Python, True compares equal to the first request ID (1).
    return type(rid) is type(expected_id) and rid == expected_id


def _iter_sse_lines(stream):
    """Ignore one leading UTF-8 BOM per stream and tolerate stray bytes."""
    for index, raw_line in enumerate(stream):
        encoding = "utf-8-sig" if index == 0 else "utf-8"
        yield raw_line.decode(encoding, errors="replace").rstrip("\n\r")


def _response_socket(resp):
    """The socket under a urlopen() response, or None when not reachable."""
    try:
        return resp.fp.raw._sock
    except AttributeError:
        return None


def _close_quietly(resp) -> None:
    try:
        resp.close()
    except Exception:
        pass


class McpClient:
    """Single MCP Server client supporting stdio, SSE and Streamable HTTP transports."""

    def __init__(self, config: dict):
        """
        config examples:
          stdio:           {"name": "filesystem", "type": "stdio", "command": "npx", "args": [...]}
          SSE:             {"name": "my-api",    "type": "sse",   "url": "http://localhost:8000/sse"}
          streamable-http: {"name": "pubmed",    "type": "streamable-http", "url": "https://x/mcp"}
        """
        self.config = config
        self.name: str = config.get("name", "unknown")
        raw_transport: str = config.get("type", "stdio")
        # Per-server timeout for tool calls (default 120s, suitable for data queries)
        self._timeout: int = int(config.get("timeout", 120))
        # Same normalization the console validates with, since a hand-edited
        # mcp.json skips validation. An unknown type is left for initialize()
        # to report rather than raising here.
        try:
            from agent.tools.mcp.service import normalize_transport

            self.transport: str = normalize_transport(
                raw_transport, has_url=bool(config.get("url"))
            )
        except Exception:
            self.transport = (
                raw_transport.strip().lower()
                if isinstance(raw_transport, str)
                else "stdio"
            )

        # stdio state
        self._proc: Optional[subprocess.Popen] = None
        self._read_queue: queue.Queue = queue.Queue()

        # SSE state. Responses arrive on the long-lived GET stream, so a reader
        # thread hands each one to the request waiting on its id.
        self._sse_url: Optional[str] = None
        self._post_url: Optional[str] = None  # endpoint for sending messages (resolved from SSE)
        self._sse_stream = None
        self._sse_lines = None
        self._sse_alive = False
        self._sse_pending: dict = {}
        self._sse_lock = threading.Lock()
        self._sse_reconnect_lock = threading.Lock()

        # Streamable HTTP state
        self._http_url: Optional[str] = None
        self._http_headers: dict = {}  # extra headers from user config (e.g. Authorization)
        self._http_session_id: Optional[str] = None  # Mcp-Session-Id assigned by the server
        self._http_protocol_version: Optional[str] = None

        # OAuth state (streamable-http only). Lazily created when the server
        # responds with 401 and the user has not supplied a static token.
        self._oauth = None  # OAuthHandler instance
        # Set to True once a 401 could not be satisfied and the user must
        # complete the browser authorization. Callers can surface this state.
        self.needs_auth: bool = False

        # Shared state
        self._next_id = 1
        self._id_lock = threading.Lock()
        # _call_lock serializes all requests on the single stdio pipe.
        # SSE and streamable-http use independent HTTP requests, so they
        # do not acquire this lock (see _send_request).
        self._call_lock = threading.Lock()
        # _http_lock protects _http_session_id initialization across
        # concurrent streamable-http requests.
        self._http_lock = threading.Lock()
        # Blocks new requests while an expired session is being replaced.
        # An RLock lets the recovery handshake use the normal HTTP path.
        self._http_reinit_lock = threading.RLock()
        self._initialized = False
        self._closed = False
        self._handshake_error: Optional[BaseException] = None
        # Reason the last initialize() failed, for callers that show it.
        self.last_error: Optional[str] = None

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def initialize(self) -> bool:
        """Connect and perform the MCP handshake. Returns True on success."""
        self.last_error = None
        self._closed = False
        try:
            if self.transport == "stdio":
                if is_mobile():
                    # The mobile app cannot spawn local processes.
                    self.last_error = "stdio MCP servers are not supported on mobile; use a remote (SSE / Streamable HTTP) server"
                    logger.warning(f"[MCP:{self.name}] {self.last_error}")
                    return False
                return self._init_stdio()
            elif self.transport == "sse":
                return self._init_sse()
            elif self.transport == "streamable-http":
                return self._init_streamable_http()
            else:
                logger.warning(f"[MCP:{self.name}] Unknown transport type: {self.transport!r}")
                return False
        except Exception as e:
            self.last_error = str(e)
            logger.warning(f"[MCP:{self.name}] Initialization failed: {e}")
            return False

    def list_tools(self, *, raise_on_error: bool = False) -> list:
        """Return the tool list from this server.

        Each item is a dict: {"name": str, "description": str, "inputSchema": dict}
        Set raise_on_error to distinguish failed discovery from an empty list.
        """
        try:
            tools = []
            params = {}
            seen_cursors = set()
            while True:
                resp = self._send_request("tools/list", params)
                self._raise_for_rpc_error(resp)
                page = resp.get("result") or {}
                tools.extend(page.get("tools", []))
                cursor = page.get("nextCursor")
                if not cursor:
                    break
                if cursor in seen_cursors:
                    raise ValueError("tools/list returned a repeated pagination cursor")
                seen_cursors.add(cursor)
                params = {"cursor": cursor}
            return [
                {
                    "name": t.get("name", ""),
                    "description": t.get("description", ""),
                    "inputSchema": t.get("inputSchema", {}),
                }
                for t in tools
            ]
        except Exception as e:
            if raise_on_error:
                raise
            logger.warning(f"[MCP:{self.name}] list_tools failed: {e}")
            return []

    def call_tool(self, name: str, arguments: dict) -> str:
        """Return successful tool text; raise McpToolCallError when the call fails."""
        try:
            resp = self._send_request("tools/call", {"name": name, "arguments": arguments})
            self._raise_for_rpc_error(resp)
            result = resp.get("result") or {}
            content = result.get("content", [])
            parts = []
            has_text = False
            for item in content:
                if item.get("type") == "resource_link":
                    # Keep the reference in order without fetching it or
                    # displacing the structured fallback for non-text results.
                    uri = item.get("uri")
                    if isinstance(uri, str) and uri.strip():
                        parts.append(uri)
                    continue
                if item.get("type") == "text":
                    value = item.get("text", "")
                elif item.get("type") == "resource":
                    # An embedded text resource carries the payload itself
                    # (e.g. a file's contents); binary blobs are skipped.
                    value = (item.get("resource") or {}).get("text")
                else:
                    continue
                if isinstance(value, str):
                    parts.append(value)
                    has_text = has_text or bool(value.strip())
            text = "\n".join(parts)
            if "structuredContent" in result and not has_text:
                text = json.dumps(result["structuredContent"], ensure_ascii=False)
            if result.get("isError"):
                raise McpToolExecutionError(text or "MCP tool execution failed")
            return text
        except McpToolCallError:
            raise
        except Exception as e:
            logger.warning(f"[MCP:{self.name}] call_tool({name}) failed: {e}")
            raise McpToolCallError(f"Error: {e}") from e

    def _raise_for_rpc_error(self, resp: dict) -> None:
        """Raise when a response is a JSON-RPC error rather than a result.

        A JSON-RPC error carries no ``result`` key, so reading
        ``resp["result"]["tools"]`` from one yields an empty list and the
        failure is reported to the model as "this server has no tools" or "this
        tool returned nothing" — the server's own message is dropped. The
        handshake already treats ``error`` as fatal; a tools/list and a
        tools/call are no different.

        A missing response is that same failure with even less to say. A
        JSON-RPC response carries exactly one of ``result`` or ``error``, so a
        dict with neither is not a response: ``_streamable_http_post`` hands
        back ``{}`` when a server answers ``202 Accepted`` (or 200 with an
        empty body) to a request that expected one, and ``call_tool`` read that
        as a successful call with no output.
        """
        error = resp.get("error") if isinstance(resp, dict) else None
        if error is None and (not isinstance(resp, dict) or "result" not in resp):
            raise RuntimeError(
                f"MCP server returned no JSON-RPC response for [{self.name}] "
                "(neither result nor error)"
            )
        if not error:
            return
        if isinstance(error, dict):
            message = error.get("message") or str(error)
            code = error.get("code")
            detail = f"[{code}] {message}" if code is not None else message
        else:
            detail = str(error)
        raise RuntimeError(f"MCP server error: {detail}")

    def shutdown(self):
        """Close the connection / terminate the child process."""
        if self._proc is not None:
            try:
                self._proc.stdin.close()
            except Exception:
                pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
            logger.debug(f"[MCP:{self.name}] stdio process terminated")

        # Best-effort streamable-http session termination
        if self.transport == "streamable-http" and self._http_session_id and self._http_url:
            try:
                req = urllib.request.Request(
                    self._http_url,
                    method="DELETE",
                    headers=self._streamable_http_headers(self._http_session_id),
                )
                with urllib.request.urlopen(req, timeout=5):
                    pass
            except Exception:
                pass
            self._http_session_id = None

        self._sse_close_stream()
        self._http_protocol_version = None
        self._initialized = False
        self._closed = True

    # ------------------------------------------------------------------
    # stdio transport
    # ------------------------------------------------------------------

    def _init_stdio(self) -> bool:
        command = self.config.get("command")
        if not command:
            logger.warning(f"[MCP:{self.name}] stdio config missing 'command'")
            return False

        if not self._command_allowed(command):
            return False

        args = self.config.get("args", [])
        env = self._build_stdio_env(self.config.get("env", None))
        executable = self._resolve_executable(command, env)

        self._proc = subprocess.Popen(
            [executable] + list(args),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        logger.debug(f"[MCP:{self.name}] stdio process started (pid={self._proc.pid})")

        threading.Thread(
            target=self._drain_stderr, daemon=True, name=f"mcp-stderr-{self.name}"
        ).start()
        threading.Thread(
            target=self._drain_stdout, daemon=True, name=f"mcp-stdout-{self.name}"
        ).start()

        if not self._handshake():
            # start_all() drops a failed client, so reap the child here.
            self.shutdown()
            return False
        return True

    def _resolve_executable(self, command: str, env: dict) -> str:
        """Resolve ``command`` to a full path using the subprocess PATH.

        Popen without a shell does not apply PATHEXT on Windows, so shims like
        ``npx`` / ``uvx`` (really ``npx.cmd``) fail with WinError 2 unless
        resolved first.
        """
        path = env.get("PATH") or env.get("Path") or os.environ.get("PATH")
        resolved = shutil.which(command, path=path)
        if resolved:
            return resolved
        logger.warning(
            f"[MCP:{self.name}] command '{command}' not found in PATH; "
            f"make sure it is installed (e.g. Node.js for npx)"
        )
        return command

    def _command_allowed(self, command: str) -> bool:
        """Check the executable against an optional command allowlist.

        Disabled by default (empty allowlist = allow everything) to keep
        existing mcp.json configs working. Set config.json's
        ``mcp_stdio_command_allowlist`` (e.g. ["npx", "node", "python", "uvx"])
        to restrict which executables MCP stdio servers may launch.
        """
        try:
            from config import conf
            allowlist = conf().get("mcp_stdio_command_allowlist") or []
        except Exception:
            allowlist = []
        if not allowlist:
            return True
        base = os.path.basename(str(command)).lower()
        if base.endswith(".exe"):
            base = base[:-4]
        if base in {str(c).lower() for c in allowlist}:
            return True
        logger.warning(
            f"[MCP:{self.name}] command '{command}' not in "
            f"mcp_stdio_command_allowlist, refusing to start"
        )
        return False

    def _build_stdio_env(self, extra_env) -> dict:
        """Build the environment for a stdio MCP subprocess.

        By default only safe system vars plus the user's explicit ``env``
        block are passed through, so API keys in the agent's own environment
        are not leaked to the subprocess. Set the per-server config
        ``inherit_full_env: true`` to restore full inheritance (obviously
        sensitive names are still stripped).
        """
        extra_env = extra_env or {}
        if self.config.get("inherit_full_env"):
            env = {
                k: v for k, v in os.environ.items()
                if not any(p in k.upper() for p in _STDIO_ENV_SENSITIVE)
            }
        else:
            env = {k: os.environ[k] for k in _STDIO_ENV_PASSTHROUGH if k in os.environ}
        # User-declared env is explicit authorization, always applied last.
        env.update({str(k): str(v) for k, v in extra_env.items()})
        return env

    def _url_allowed(self, url: str) -> bool:
        """SSRF guard for remote (SSE / streamable-http) MCP endpoints.

        Delegates to the shared ``validate_url_safe`` helper, which is a no-op
        unless ``web_security_ssrf_protection`` is enabled, so local/LAN MCP
        servers keep working by default.
        """
        try:
            from agent.tools.utils.url_safety import validate_url_safe
            validate_url_safe(url)
            return True
        except ValueError as e:
            self.last_error = f"url blocked: {e}"
            logger.warning(f"[MCP:{self.name}] url blocked: {e}")
            return False

    def _drain_stderr(self):
        # A localized diagnostic must not stop the reader and leave the
        # child blocked on a full pipe. Keep JSON-RPC on stdout strict.
        stderr = self._proc.stderr
        stderr.reconfigure(errors="replace")
        for line in stderr:
            line = line.strip()
            if line:
                logger.warning(f"[MCP:{self.name}] stderr: {line}")

    def _drain_stdout(self):
        """Background thread: read lines from stdout and put them into the queue."""
        try:
            for line in self._proc.stdout:
                self._read_queue.put(line)
        except Exception:
            pass
        finally:
            try:
                self._read_queue.put("")
            except Exception:
                pass

    def _readline_with_timeout(self, timeout: Optional[float] = None) -> str:
        """Read one line from stdio stdout with a hard timeout (cross-platform).

        ``timeout`` may be the *remaining* share of a larger budget rather than
        a whole number of seconds, so it is formatted for display rather than
        interpolated raw. Defaults to the per-server timeout from mcp.json.
        """
        effective = timeout if timeout is not None else self._timeout
        try:
            line = self._read_queue.get(timeout=effective)
        except queue.Empty:
            raise TimeoutError(
                f"[MCP:{self.name}] stdio read timed out after {effective:g}s"
            )
        if not line:
            raise IOError(f"[MCP:{self.name}] stdio process closed unexpectedly")
        return line

    def _stdio_send(self, message: dict) -> dict:
        """Send a JSON-RPC message over stdio and read the response."""
        raw = json.dumps(message) + "\n"
        self._proc.stdin.write(raw)
        self._proc.stdin.flush()

        expected_id = message.get("id")
        # One deadline for the whole exchange: skipped lines (notifications,
        # stale ids) would otherwise reset a per-read timeout forever.
        deadline = time.monotonic() + self._timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"[MCP:{self.name}] stdio read timed out after {self._timeout}s "
                    f"waiting for a response to {message.get('method')!r}"
                )
            line = self._readline_with_timeout(remaining)
            if not line:
                raise IOError(f"[MCP:{self.name}] stdio process closed unexpectedly")
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            if "id" not in data:
                logger.debug(f"[MCP:{self.name}] notification skipped: {data.get('method', '?')}")
                continue
            if "method" in data:
                # A request from the server. Its id is in the server's own
                # numbering and may equal ours, so it must never be taken for
                # the response we are waiting on.
                self._answer_stdio_server_request(data)
                continue
            # Verify response id matches request id to avoid consuming a stale
            # response left over from a previously failed/timed-out request.
            if data.get("id") != expected_id:
                logger.warning(
                    f"[MCP:{self.name}] Stale response id={data.get('id')} "
                    f"(expected {expected_id}), skipping"
                )
                continue
            return data

    def _server_reply(self, request: dict) -> dict:
        """Either side can ping. We advertise no other client capabilities."""
        method = request.get("method")
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request["id"], "result": {}}
        logger.debug(f"[MCP:{self.name}] unsupported server request: {method}")
        return {
            "jsonrpc": "2.0",
            "id": request["id"],
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def _answer_stdio_server_request(self, request: dict) -> None:
        """Runs under the call lock that guards stdin."""
        try:
            self._proc.stdin.write(json.dumps(self._server_reply(request)) + "\n")
            self._proc.stdin.flush()
        except Exception as e:
            logger.debug(f"[MCP:{self.name}] could not answer server {request.get('method')}: {e}")

    # ------------------------------------------------------------------
    # SSE transport
    # ------------------------------------------------------------------

    def _init_sse(self) -> bool:
        url = self.config.get("url")
        if not url:
            logger.warning(f"[MCP:{self.name}] SSE config missing 'url'")
            return False

        if not self._url_allowed(url):
            return False

        self._sse_url = url
        extra_headers = self.config.get("headers") or {}
        if isinstance(extra_headers, dict):
            self._http_headers = {str(k): str(v) for k, v in extra_headers.items()}

        return self._sse_connect()

    def _sse_connect(self) -> bool:
        """Open the event stream, start its reader and run the handshake."""
        try:
            self._post_url = self._sse_discover_endpoint()
        except Exception as e:
            self.last_error = f"SSE endpoint discovery failed: {e}"
            logger.warning(f"[MCP:{self.name}] SSE endpoint discovery failed: {e}")
            return False

        stream, lines = self._sse_stream, self._sse_lines
        sock = _response_socket(stream)
        if sock is not None:
            try:
                sock.settimeout(_SSE_IDLE_TIMEOUT)
            except OSError:
                pass
        self._sse_alive = True
        threading.Thread(
            target=self._sse_read_loop,
            args=(stream, lines),
            name=f"mcp-sse-{self.name}",
            daemon=True,
        ).start()

        if self._handshake():
            return True
        self._sse_close_stream()
        return False

    def _sse_discover_endpoint(self) -> str:
        """Open the SSE stream and read the 'endpoint' event to learn the POST URL.

        The stream stays open on success: the server delivers every response
        over it, and most servers drop the session once it closes.
        """
        req = urllib.request.Request(
            self._sse_url,
            headers={"Accept": "text/event-stream", **self._http_headers},
        )
        endpoint = None
        deadline = time.monotonic() + _SSE_DISCOVERY_TIMEOUT
        resp = urllib.request.urlopen(req, timeout=10)
        try:
            from urllib.parse import urljoin
            lines = _iter_sse_lines(resp)
            event_name = None
            for line in lines:
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        f"[MCP:{self.name}] No endpoint event within "
                        f"{_SSE_DISCOVERY_TIMEOUT}s of opening the SSE stream"
                    )
                if line == "":
                    event_name = None
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    event_name = line[len("event:"):].strip() or None
                    continue
                if line.startswith("data:"):
                    if event_name is not None and event_name != "endpoint":
                        continue
                    data = line[len("data:"):].strip()
                    if not data:
                        continue
                    # Some servers send JSON with a "uri" or plain path
                    if data.startswith("{"):
                        parsed = json.loads(data)
                        raw_endpoint = (
                            parsed.get("uri") or parsed.get("url") or parsed.get("endpoint")
                            if isinstance(parsed, dict)
                            else None
                        )
                    else:
                        raw_endpoint = data
                    if isinstance(raw_endpoint, str) and raw_endpoint.strip():
                        endpoint = urljoin(self._sse_url, raw_endpoint.strip())
                        break
            if not endpoint:
                raise ValueError(f"[MCP:{self.name}] No endpoint event received from SSE stream")
            # Re-validate the server-supplied POST endpoint to block redirects
            # into internal addresses (SSRF guard; no-op when protection is off).
            from agent.tools.utils.url_safety import validate_url_safe
            validate_url_safe(endpoint)
        except BaseException:
            _close_quietly(resp)
            raise
        self._sse_stream, self._sse_lines = resp, lines
        return endpoint

    def _sse_read_loop(self, stream, lines) -> None:
        """Hand each JSON-RPC response on the stream to its waiting request."""
        event, data_buf = "message", []
        try:
            for line in lines:
                if line == "":
                    if data_buf and event == "message":
                        self._sse_deliver("\n".join(data_buf))
                    event, data_buf = "message", []
                elif line.startswith(":"):
                    continue
                elif line.startswith("event:"):
                    event = line[len("event:"):].strip() or "message"
                elif line.startswith("data:"):
                    data_buf.append(line[len("data:"):].lstrip())
        except Exception as e:
            if self._sse_stream is stream:
                logger.debug(f"[MCP:{self.name}] SSE stream ended: {e}")
        waiters = []
        with self._sse_lock:
            if self._sse_stream is stream:
                self._sse_alive = False
                waiters = list(self._sse_pending.values())
        for waiter in waiters:
            waiter.put(_SSE_CLOSED)

    def _sse_deliver(self, payload: str) -> None:
        try:
            msg = json.loads(payload)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict) or "id" not in msg or "method" in msg:
            return
        with self._sse_lock:
            waiter = self._sse_pending.get(msg.get("id"))
        if waiter is not None:
            waiter.put(msg)

    def _sse_close_stream(self) -> None:
        with self._sse_lock:
            stream, self._sse_stream = self._sse_stream, None
            self._sse_lines = None
            self._sse_alive = False
            waiters = list(self._sse_pending.values())
        for waiter in waiters:
            waiter.put(_SSE_CLOSED)
        if stream is None:
            return
        # close() alone does not wake a reader blocked in recv().
        sock = _response_socket(stream)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        _close_quietly(stream)

    def _sse_reconnect(self) -> None:
        """Reopen a dropped stream; the server forgot the old session with it."""
        with self._sse_reconnect_lock:
            if self._sse_alive:
                return
            logger.info(f"[MCP:{self.name}] SSE stream closed, reconnecting")
            self._sse_close_stream()
            if not self._sse_connect():
                # A failed handshake clears this; keep it set so the next
                # request tries again instead of failing as uninitialized.
                self._initialized = True
                raise IOError(
                    f"[MCP:{self.name}] SSE reconnect failed: {self.last_error}"
                )

    def _sse_send(self, message: dict) -> dict:
        """POST a JSON-RPC request and wait for its response.

        Spec-conforming servers answer the POST with 202 and push the response
        over the event stream; some reply in the POST body instead, so both are
        accepted. The whole exchange shares one self._timeout budget.
        """
        if message.get("method") != "initialize" and not self._sse_alive:
            self._sse_reconnect()

        deadline = time.monotonic() + self._timeout
        rid = message.get("id")
        waiter: queue.Queue = queue.Queue()
        with self._sse_lock:
            self._sse_pending[rid] = waiter
        try:
            direct = self._sse_post(message, deadline)
            # A stale POST body must not displace the matching event on the stream.
            if direct is not None and _matches_post_id(direct, rid):
                return direct
            remaining = deadline - time.monotonic()
            try:
                msg = wait_for_event(waiter, max(remaining, 0))
            except queue.Empty:
                raise TimeoutError(
                    f"[MCP:{self.name}] SSE response timed out after {self._timeout}s"
                )
            if msg is _SSE_CLOSED:
                raise IOError(f"[MCP:{self.name}] SSE stream closed before response")
            return msg
        finally:
            with self._sse_lock:
                self._sse_pending.pop(rid, None)

    def _sse_post(self, message: dict, deadline: float) -> Optional[dict]:
        """POST to the message endpoint; return a JSON-RPC reply found in the body.

        The socket timeout resets on every byte, so the body is read in bounded
        chunks against the deadline; one stalled server would otherwise block
        every server queued behind it on the loader thread.
        """
        body = json.dumps(message).encode("utf-8")
        req = urllib.request.Request(
            self._post_url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", **self._http_headers},
        )
        try:
            resp = open_post(self, req, message)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="ignore")
            except Exception:
                pass
            raise McpHttpStatusError(
                f"[MCP:{self.name}] SSE POST HTTP {e.code}: {detail[:200]}", e.code
            )
        with resp:
            buf = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"[MCP:{self.name}] SSE response read timed out after "
                        f"{self._timeout}s"
                    )
                try:
                    chunk = resp.read1(65536)
                except AttributeError:
                    # Without read1, fall back to a read bounded by the remaining budget.
                    chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > _SSE_RESPONSE_MAX_BYTES:
                    raise IOError(
                        f"[MCP:{self.name}] SSE response exceeded "
                        f"{_SSE_RESPONSE_MAX_BYTES} bytes"
                    )
        try:
            parsed = json.loads(buf.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        if isinstance(parsed, dict) and ("result" in parsed or "error" in parsed):
            return parsed
        return None

    # ------------------------------------------------------------------
    # Streamable HTTP transport (MCP spec 2025-03-26)
    # ------------------------------------------------------------------

    def _init_streamable_http(self) -> bool:
        url = self.config.get("url")
        if not url:
            logger.warning(f"[MCP:{self.name}] streamable-http config missing 'url'")
            return False

        if not self._url_allowed(url):
            return False

        self._http_url = url
        # Allow user-provided headers (e.g. {"Authorization": "Bearer xxx"})
        extra_headers = self.config.get("headers") or {}
        if isinstance(extra_headers, dict):
            self._http_headers = {str(k): str(v) for k, v in extra_headers.items()}

        # Restore any previously stored OAuth credentials for this server so a
        # restart reuses the token instead of forcing re-authorization.
        self._maybe_load_oauth()

        if self._handshake(log_failure=False):
            return True
        code = getattr(self._handshake_error, "code", None)
        if code not in _STREAMABLE_FALLBACK_STATUSES:
            logger.warning(f"[MCP:{self.name}] Handshake initialize failed: {self.last_error}")
            return False

        logger.info(
            f"[MCP:{self.name}] streamable-http initialize got HTTP {code}, "
            f"retrying with the SSE transport"
        )
        streamable_error = self.last_error
        self.transport = "sse"
        self._http_session_id = None
        if self._init_sse():
            return True
        self.last_error = f"{streamable_error}; SSE fallback: {self.last_error}"
        logger.warning(f"[MCP:{self.name}] Handshake initialize failed: {self.last_error}")
        self.transport = "streamable-http"
        return False

    # ------------------------------------------------------------------
    # OAuth helpers (streamable-http only)
    # ------------------------------------------------------------------

    def _has_static_auth(self) -> bool:
        """True when the user supplied their own Authorization header."""
        return any(k.lower() == "authorization" for k in self._http_headers)

    def _maybe_load_oauth(self) -> None:
        """Attach an OAuthHandler when stored credentials exist for this server."""
        if self._has_static_auth():
            return
        try:
            from agent.tools.mcp.mcp_oauth import OAuthHandler, load_server_record
        except Exception:
            return
        rec = load_server_record(self.name)
        # Only create a handler when we have something to reuse; otherwise it
        # is created lazily on the first 401.
        if rec.get("access_token") or rec.get("client_id"):
            self._oauth = OAuthHandler(
                server_name=self.name,
                resource_url=self._http_url,
                redirect_uri=_oauth_redirect_uri(),
                scope=self.config.get("scope", ""),
            )

    def _current_bearer(self) -> Optional[str]:
        """Return a valid access token, refreshing if needed."""
        if self._oauth is None:
            return None
        return self._oauth.get_valid_access_token()

    def _begin_oauth(self, www_authenticate: str = "") -> None:
        """Kick off the OAuth flow after a 401: discover, register, prompt user."""
        if self._has_static_auth():
            return
        try:
            from agent.tools.mcp.mcp_oauth import OAuthHandler
        except Exception as e:
            logger.warning(f"[MCP:{self.name}] OAuth module unavailable: {e}")
            return

        if self._oauth is None:
            self._oauth = OAuthHandler(
                server_name=self.name,
                resource_url=self._http_url,
                redirect_uri=_oauth_redirect_uri(),
                scope=self.config.get("scope", ""),
            )

        if not self._oauth.ensure_registered(www_authenticate):
            logger.warning(
                f"[MCP:{self.name}] OAuth discovery/registration failed; "
                f"cannot authorize automatically"
            )
            return

        auth_url = self._oauth.build_authorization_url()
        if not auth_url:
            logger.warning(f"[MCP:{self.name}] Failed to build authorization URL")
            return

        self.needs_auth = True
        logger.warning(
            f"[MCP:{self.name}] ⚠️  Authorization required. Open this URL in a "
            f"browser to authorize, then this server will come online automatically:\n"
            f"    {auth_url}"
        )
        # On a machine with a local browser (desktop/dev), open it directly.
        if is_desktop() or not os.environ.get("COW_HEADLESS"):
            try:
                import webbrowser
                webbrowser.open(auth_url)
            except Exception:
                pass

    def _streamable_http_send(self, message: dict) -> dict:
        """POST a JSON-RPC request and return the response (JSON or SSE-wrapped)."""
        return self._streamable_http_post(message, expect_response=True)

    def _handle_401(
        self,
        err,
        message: dict,
        expect_response: bool,
        retried: bool,
        session_retried: bool = False,
    ) -> dict:
        """Handle a 401: refresh the token and retry once, else begin OAuth."""
        www_auth = ""
        try:
            www_auth = err.headers.get("WWW-Authenticate", "") or ""
        except Exception:
            pass
        try:
            err.read()
        except Exception:
            pass
        check_stopped()

        # First try a silent refresh with the stored refresh token.
        if not retried and self._oauth is not None and self._oauth.refresh():
            logger.info(f"[MCP:{self.name}] Token refreshed after 401, retrying")
            return self._streamable_http_post(
                message,
                expect_response,
                _retried=True,
                _session_retried=session_retried,
            )

        # No usable token — start (or restart) the interactive OAuth flow.
        self._begin_oauth(www_auth)
        raise IOError(
            f"[MCP:{self.name}] streamable-http HTTP 401: authorization required "
            f"(complete the OAuth flow to enable this server)"
        )

    def _streamable_http_headers(self, session_id: Optional[str]) -> dict:
        headers = {}
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        # Stateless servers need the negotiated version even without a session ID.
        if self._http_protocol_version:
            headers["MCP-Protocol-Version"] = self._http_protocol_version
        headers.update(self._http_headers)
        return headers

    def _streamable_http_post(
        self,
        message: dict,
        expect_response: bool,
        _retried: bool = False,
        _session_retried: bool = False,
    ) -> dict:
        """
        POST a JSON-RPC message over Streamable HTTP.

        Per the spec, the response Content-Type can be either:
          - application/json   -> single JSON-RPC response in body
          - text/event-stream  -> SSE stream; we read until we get a matching response
        """
        body = json.dumps(message).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        # Do not start a request between invalidating an expired session and
        # completing the replacement handshake.
        with self._http_reinit_lock:
            with self._http_lock:
                sid = self._http_session_id
            headers.update(self._streamable_http_headers(sid))
        # Inject OAuth bearer token when we have one (unless the user set a
        # static Authorization header, which takes precedence).
        if not self._has_static_auth():
            token = self._current_bearer()
            if token:
                headers["Authorization"] = f"Bearer {token}"

        req = urllib.request.Request(
            self._http_url,
            data=body,
            method="POST",
            headers=headers,
        )

        try:
            resp = open_post(self, req, message)
        except urllib.error.HTTPError as e:
            # 401 is the spec-compliant "needs authorization" signal.
            if e.code == 401 and not self._has_static_auth():
                return self._handle_401(
                    e,
                    message,
                    expect_response,
                    _retried,
                    _session_retried,
                )
            if (
                e.code == 404
                and sid
                and not _session_retried
                and message.get("method") != "initialize"
            ):
                try:
                    e.read()
                except Exception:
                    pass
                check_stopped()
                self._replace_expired_http_session(sid)
                return self._streamable_http_post(
                    message,
                    expect_response,
                    _retried=_retried,
                    _session_retried=True,
                )
            # Surface the server-provided error body for easier debugging
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="ignore")
            except Exception:
                pass
            raise McpHttpStatusError(
                f"[MCP:{self.name}] streamable-http HTTP {e.code}: {detail[:200]}",
                e.code,
            )

        with resp:
            # Capture session id assigned by the server (if any)
            session_id = resp.headers.get("Mcp-Session-Id")
            # Double-checked lock: only the first response sets the
            # session id, preventing concurrent initializers from
            # overwriting each other.
            if (
                session_id
                and (message.get("method") == "initialize" or sid is None)
                and not self._http_session_id
            ):
                with self._http_lock:
                    if not self._http_session_id:
                        self._http_session_id = session_id

            status = resp.status if hasattr(resp, "status") else resp.getcode()

            # Notifications: server may reply with 202 Accepted and no body
            if not expect_response or status == 202:
                try:
                    resp.read()
                except Exception:
                    pass
                return {}

            content_type = (resp.headers.get("Content-Type") or "").lower()
            expected_id = message.get("id")

            if "text/event-stream" in content_type:
                # A concurrent call can replace the session while this stream
                # is open. Replies belong to the session that sent the request.
                if session_id:
                    headers.setdefault("Mcp-Session-Id", session_id)
                return self._read_sse_response(resp, expected_id, reply_headers=headers)

            raw = resp.read().decode("utf-8")
            if not raw:
                return {}
            reply = json.loads(raw)
            if isinstance(reply, dict) and reply and not _matches_post_id(reply, expected_id):
                raise IOError(f"[MCP:{self.name}] HTTP response ID does not match request {expected_id}")
            return reply

    def _replace_expired_http_session(self, expired_session_id: str) -> None:
        """Replace an expired Streamable HTTP session once across callers."""
        with self._http_reinit_lock:
            with self._http_lock:
                if self._http_session_id != expired_session_id:
                    if not self._initialized:
                        raise IOError(
                            f"[MCP:{self.name}] failed to reinitialize expired HTTP session"
                        )
                    return
                self._http_session_id = None

            if not self._handshake():
                raise IOError(
                    f"[MCP:{self.name}] failed to reinitialize expired HTTP session"
                )

    def _answer_http_server_request(self, message: dict, headers: dict, deadline: float) -> None:
        if type(message["id"]) not in (int, str) or not isinstance(message["method"], str):
            return
        # Reply on the original session only: a 404 here must never replay
        # the server's request ID against a replacement session.
        req = urllib.request.Request(
            self._http_url, data=json.dumps(self._server_reply(message)).encode("utf-8"),
            headers=headers, method="POST",
        )
        try:
            post_reply(req, deadline - time.monotonic())
        except urllib.error.HTTPError as e:
            # The original stream can still carry a valid tool result.
            e.close()
            logger.debug(f"[MCP:{self.name}] server rejected reply: HTTP {e.code}")

    def _read_sse_response(self, resp, expected_id, timeout: Optional[float] = None,
                           *, reply_headers: Optional[dict] = None) -> dict:
        """Read an SSE stream and return the first JSON-RPC response with matching id.

        urlopen()'s timeout is per read and keepalive comments reset it, so the
        loop carries its own total deadline (the per-server mcp.json timeout
        unless one is given).
        """
        effective = timeout if timeout is not None else self._timeout
        deadline = time.monotonic() + effective
        data_buf: list = []
        for line in _iter_sse_lines(resp):
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"[MCP:{self.name}] streamable-http SSE response read "
                    f"timed out after {effective}s"
                )
            if line == "":
                # End of an SSE event, attempt to parse accumulated data
                if data_buf:
                    payload = "\n".join(data_buf)
                    data_buf = []
                    try:
                        msg = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict) or "id" not in msg:
                        continue
                    # Server requests use their own IDs, which can equal ours.
                    if "method" in msg:
                        if reply_headers is not None:
                            self._answer_http_server_request(msg, reply_headers, deadline)
                        continue
                    if expected_id is None or msg.get("id") == expected_id:
                        return msg
                continue
            if line.startswith(":"):
                continue  # SSE comment / keepalive
            if line.startswith("data:"):
                data_buf.append(line[len("data:"):].lstrip())
            # Ignore 'event:' / 'id:' lines; we only care about JSON-RPC payloads

        raise IOError(f"[MCP:{self.name}] streamable-http SSE stream closed before response")

    # ------------------------------------------------------------------
    # Common JSON-RPC helpers
    # ------------------------------------------------------------------

    def _next_request_id(self) -> int:
        with self._id_lock:
            rid = self._next_id
            self._next_id += 1
        return rid

    def _build_request(self, method: str, params: dict) -> dict:
        return {
            "jsonrpc": "2.0",
            "id": self._next_request_id(),
            "method": method,
            "params": params,
        }

    def _build_notification(self, method: str, params: dict) -> dict:
        return {"jsonrpc": "2.0", "method": method, "params": params}

    def _send_request(self, method: str, params: dict) -> dict:
        """Send a request and return the full response dict."""
        if not self._initialized and method != "initialize":
            raise RuntimeError(f"[MCP:{self.name}] Client not initialized")

        message = self._build_request(method, params)

        # stdio transport uses a single pipe and must be serialized.
        # SSE and streamable-http use independent HTTP requests and
        # can safely run concurrently across sessions.
        if self.transport == "stdio":
            with self._call_lock:
                return self._stdio_send(message)
        elif self.transport == "sse":
            return self._sse_send(message)
        elif self.transport == "streamable-http":
            return self._streamable_http_send(message)
        else:
            raise ValueError(f"[MCP:{self.name}] Unsupported transport: {self.transport}")

    def _send_notification(self, method: str, params: dict):
        """Fire-and-forget notification (no response expected)."""
        notification = self._build_notification(method, params)
        raw = json.dumps(notification) + "\n"

        if self.transport == "stdio":
            self._proc.stdin.write(raw)
            self._proc.stdin.flush()
        elif self.transport == "sse":
            body = raw.encode("utf-8")
            req = urllib.request.Request(
                self._post_url,
                data=body,
                method="POST",
                headers={"Content-Type": "application/json", **self._http_headers},
            )
            try:
                with urllib.request.urlopen(req, timeout=10):
                    pass
            except Exception:
                pass  # notifications are fire-and-forget
        elif self.transport == "streamable-http":
            try:
                self._streamable_http_post(notification, expect_response=False)
            except Exception:
                pass  # notifications are fire-and-forget

    def _handshake(self, log_failure: bool = True) -> bool:
        """Perform the MCP initialize / notifications/initialized handshake."""
        init_params = {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "CowAgent", "version": "1.0"},
        }
        self._handshake_error = None
        # A replacement session may negotiate a different version.
        self._http_protocol_version = None
        try:
            resp = self._send_request("initialize", init_params)
            self._raise_for_rpc_error(resp)
            # Unlike a tool's return value, InitializeResult must be an object.
            if not isinstance(resp.get("result"), dict):
                raise RuntimeError("MCP initialize response must contain a result object")
        except Exception as e:
            self._initialized = False
            self._handshake_error = e
            self.last_error = str(e)
            if log_failure:
                logger.warning(f"[MCP:{self.name}] Handshake initialize failed: {e}")
            return False

        if self.transport == "streamable-http":
            version = resp["result"].get("protocolVersion")
            if isinstance(version, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", version):
                self._http_protocol_version = version
        self._send_notification("notifications/initialized", {})
        self._initialized = True
        logger.debug(f"[MCP:{self.name}] Handshake complete")
        return True


class McpClientRegistry:
    """Global singleton managing the lifecycle of all MCP Server clients."""

    _instance = None
    _instance_lock = threading.Lock()

    def __new__(cls):
        with cls._instance_lock:
            if cls._instance is None:
                obj = super().__new__(cls)
                obj._clients: dict[str, McpClient] = {}
                obj._registry_lock = threading.Lock()
                # Process-wide pool of booted clients keyed by their *source*
                # config, so several Agents that resolve to the same shared
                # mcp.json reuse one subprocess instead of each forking its own.
                # Keyed by (mcp_json_path, server_name, config_signature): an
                # Agent with its own mcp.json, or a different command/env, gets a
                # distinct key and stays isolated.
                obj._shared_pool: dict[tuple, McpClient] = {}
                obj._shared_pool_lock = threading.Lock()
                # Per-key boot locks so that when several Agents' loader threads
                # miss the pool for the same server at once, only one forks the
                # subprocess and the rest wait and reuse it (instead of racing
                # and each booting a duplicate).
                obj._boot_locks: dict[tuple, threading.Lock] = {}
                cls._instance = obj
        return cls._instance

    @staticmethod
    def shared_key(mcp_json_path: str, server_name: str, cfg: dict) -> tuple:
        import json as _json
        try:
            sig = _json.dumps(cfg, sort_keys=True, ensure_ascii=False, default=str)
        except Exception:
            sig = repr(cfg)
        return (mcp_json_path or "", server_name, sig)

    def get_shared_client(self, key: tuple):
        """Return a live pooled client for this exact config, or None. A client
        whose subprocess has died is dropped so the caller boots a fresh one."""
        with self._shared_pool_lock:
            client = self._shared_pool.get(key)
        if client is None:
            return None
        if not self._shared_client_alive(client):
            with self._shared_pool_lock:
                # Only evict the exact object we found dead; a concurrent reload
                # may already have put a fresh one under the same key.
                if self._shared_pool.get(key) is client:
                    self._shared_pool.pop(key, None)
            return None
        return client

    def put_shared_client(self, key: tuple, client: "McpClient") -> None:
        with self._shared_pool_lock:
            self._shared_pool[key] = client

    def _boot_lock_for(self, key: tuple) -> "threading.Lock":
        with self._shared_pool_lock:
            lock = self._boot_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._boot_locks[key] = lock
            return lock

    def get_or_boot_shared(self, key: tuple, factory):
        """Return a pooled client for ``key``, booting it via ``factory`` if
        absent. Serialized per key so concurrent loader threads don't each fork
        a duplicate; distinct keys still boot in parallel.

        Returns (client, reused). ``client`` is None when ``factory`` failed to
        produce a usable client (e.g. init failed / needs auth); ``reused`` is
        True when an already-booted subprocess was handed back.
        """
        client = self.get_shared_client(key)
        if client is not None:
            return client, True
        with self._boot_lock_for(key):
            # Re-check: another thread may have booted it while we waited.
            client = self.get_shared_client(key)
            if client is not None:
                return client, True
            client = factory()
            if client is None:
                return None, False
            self.put_shared_client(key, client)
            return client, False

    @staticmethod
    def _shared_client_alive(client: "McpClient") -> bool:
        """Best-effort liveness: a shut-down client, one whose handshake failed,
        or a stdio client whose child process has exited must not be reused."""
        if getattr(client, "_closed", False):
            return False
        if (
            getattr(client, "_handshake_error", None) is not None
            and not getattr(client, "_initialized", True)
        ):
            return False
        proc = getattr(client, "_proc", None)
        if proc is not None and hasattr(proc, "poll"):
            try:
                return proc.poll() is None
            except Exception:
                return False
        return True

    def start_all(self, configs: list) -> None:
        """Initialize McpClient for each config entry; skip failures with a warning."""
        if not configs:
            return

        for cfg in configs:
            name = cfg.get("name", "<unnamed>")
            client = McpClient(cfg)
            ok = client.initialize()
            if ok:
                with self._registry_lock:
                    self._clients[name] = client
                logger.info(f"[MCP] Server '{name}' initialized successfully")
            else:
                logger.warning(f"[MCP] Server '{name}' failed to initialize — skipping")

    def get(self, server_name: str) -> Optional[McpClient]:
        """Return the initialized client for server_name, or None."""
        with self._registry_lock:
            return self._clients.get(server_name)

    def all_clients(self) -> dict:
        """Return a copy of the {name: McpClient} mapping."""
        with self._registry_lock:
            return dict(self._clients)

    def shutdown_all(self) -> None:
        """Shut down all managed and shared-pool clients."""
        with self._registry_lock:
            clients = list(self._clients.values())
            self._clients.clear()
        with self._shared_pool_lock:
            pooled = list(self._shared_pool.values())
            self._shared_pool.clear()

        seen = set()
        for client in (*clients, *pooled):
            if id(client) in seen:
                continue
            seen.add(id(client))
            try:
                client.shutdown()
            except Exception as e:
                logger.warning(f"[MCP] Error shutting down '{client.name}': {e}")

        logger.info("[MCP] All servers shut down")
