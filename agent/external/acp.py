"""A minimal Agent Client Protocol client over stdio.

ACP is JSON-RPC 2.0, one message per line, between a client (here) and an
agent program it starts as a child process. Only the client side of
protocol version 1 is implemented, and only what driving a prompt needs:
``initialize``, ``session/new``, ``session/prompt`` and ``session/cancel``
going out; ``session/update`` notifications and ``session/request_permission``
requests coming in. The client offers no file system or terminal of its own,
so the agent uses its own tools and asks before acting.
"""

from __future__ import annotations

import collections
import itertools
import json
import os
import signal
import subprocess
import sys
import threading
from typing import Any, Callable, Dict, List, Optional

from common.log import logger

PROTOCOL_VERSION = 1

METHOD_NOT_FOUND = -32601
INTERNAL_ERROR = -32603
AUTH_REQUIRED = -32000

_STDERR_LINES = 40


class AcpError(Exception):
    """An error reply from the agent, or the connection failing under a call."""

    def __init__(self, message: str, code: Optional[int] = None, data: Any = None):
        super().__init__(message)
        self.code = code
        self.data = data


class PendingCall:
    """A request in flight: ``wait`` for it, then read ``value()``."""

    __slots__ = ("event", "result", "error")

    def __init__(self):
        self.event = threading.Event()
        self.result: Any = None
        self.error: Optional[AcpError] = None

    def wait(self, timeout: Optional[float] = None) -> bool:
        return self.event.wait(timeout)

    def value(self) -> Any:
        if self.error is not None:
            raise self.error
        return self.result


class AcpConnection:
    """One child process and the JSON-RPC traffic with it.

    ``on_notification(method, params)`` runs on the reader thread and must be
    quick. ``on_request(method, params)`` runs on a thread of its own per
    request and returns the result, or raises :class:`AcpError`.
    """

    def __init__(
        self,
        argv: List[str],
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        on_notification: Optional[Callable[[str, dict], None]] = None,
        on_request: Optional[Callable[[str, dict], Any]] = None,
        label: str = "acp",
    ):
        self.argv = list(argv)
        self.cwd = cwd
        self.env = env
        self.label = label
        self._on_notification = on_notification
        self._on_request = on_request
        self._proc: Optional[subprocess.Popen] = None
        self._write_lock = threading.Lock()
        self._pending: Dict[int, PendingCall] = {}
        self._pending_lock = threading.Lock()
        self._ids = itertools.count(1)
        self._stderr = collections.deque(maxlen=_STDERR_LINES)
        self._closed = threading.Event()

    # ---- lifecycle --------------------------------------------------------

    def start(self) -> None:
        kwargs: Dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            # Own process group, so stopping it also stops what it started
            # (an npx wrapper and the agent under it).
            kwargs["start_new_session"] = True
        self._proc = subprocess.Popen(
            self.argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.cwd or None,
            env=self.env,
            **kwargs,
        )
        threading.Thread(target=self._read_stdout, name=f"{self.label}-out", daemon=True).start()
        threading.Thread(target=self._read_stderr, name=f"{self.label}-err", daemon=True).start()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None and not self._closed.is_set()

    def stderr_tail(self, lines: int = 10) -> str:
        return "\n".join(list(self._stderr)[-lines:])

    def close(self, grace: float = 3.0) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            self._signal(proc, terminate=True)
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                self._signal(proc, terminate=False)
                try:
                    proc.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    logger.warning(f"[ACP] {self.label}: process {proc.pid} did not exit")
        self._fail_pending(AcpError("connection closed"))

    @staticmethod
    def _signal(proc: subprocess.Popen, terminate: bool) -> None:
        try:
            if sys.platform == "win32":
                if terminate:
                    proc.terminate()
                else:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
            else:
                os.killpg(proc.pid, signal.SIGTERM if terminate else signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    # ---- outgoing ---------------------------------------------------------

    def _send(self, message: dict) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or not self.alive:
            raise AcpError("agent process is not running")
        line = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with self._write_lock:
                proc.stdin.write(line)
                proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as e:
            raise AcpError(f"agent process is not accepting input: {e}")

    def begin(self, method: str, params: dict) -> PendingCall:
        """Send a request without waiting for it."""
        request_id = next(self._ids)
        pending = PendingCall()
        with self._pending_lock:
            self._pending[request_id] = pending
        try:
            self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        except AcpError:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise
        return pending

    def request(self, method: str, params: dict, timeout: Optional[float] = None) -> Any:
        """Send a request and wait for its result."""
        pending = self.begin(method, params)
        if not pending.wait(timeout):
            self._forget(pending)
            raise TimeoutError(f"{method} timed out")
        self._forget(pending)
        return pending.value()

    def _forget(self, pending: PendingCall) -> None:
        with self._pending_lock:
            for key, value in list(self._pending.items()):
                if value is pending:
                    del self._pending[key]

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    # ---- incoming ---------------------------------------------------------

    def _read_stdout(self) -> None:
        proc = self._proc
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    # Agents sometimes print banners to stdout; not protocol.
                    logger.debug(f"[ACP] {self.label}: non-JSON line ignored: {line[:200]}")
                    continue
                if isinstance(message, dict):
                    self._dispatch(message)
        except Exception as e:
            logger.debug(f"[ACP] {self.label}: reader stopped: {e}")
        finally:
            code = proc.poll()
            tail = self.stderr_tail(5)
            reason = "agent process exited" + (f" (code {code})" if code is not None else "")
            if tail:
                reason += f": {tail}"
            self._fail_pending(AcpError(reason))

    def _read_stderr(self) -> None:
        try:
            for raw in iter(self._proc.stderr.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line:
                    self._stderr.append(line[:500])
        except Exception:
            pass

    def _dispatch(self, message: dict) -> None:
        method = message.get("method")
        if method is None:
            self._resolve(message)
            return
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if "id" not in message:
            if self._on_notification is not None:
                try:
                    self._on_notification(method, params)
                except Exception as e:
                    logger.warning(f"[ACP] {self.label}: notification handler failed: {e}")
            return
        threading.Thread(
            target=self._serve_request, args=(message["id"], method, params),
            name=f"{self.label}-req", daemon=True,
        ).start()

    def _resolve(self, message: dict) -> None:
        try:
            request_id = int(message.get("id"))
        except (TypeError, ValueError):
            return
        with self._pending_lock:
            pending = self._pending.pop(request_id, None)
        if pending is None:
            return
        error = message.get("error")
        if isinstance(error, dict):
            pending.error = AcpError(
                str(error.get("message") or "error"), code=error.get("code"), data=error.get("data"),
            )
        else:
            pending.result = message.get("result")
        pending.event.set()

    def _serve_request(self, request_id, method: str, params: dict) -> None:
        reply: Dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
        try:
            if self._on_request is None:
                raise AcpError(f"method not supported: {method}", code=METHOD_NOT_FOUND)
            reply["result"] = self._on_request(method, params)
        except AcpError as e:
            reply["error"] = {"code": e.code if e.code is not None else INTERNAL_ERROR, "message": str(e)}
        except Exception as e:
            logger.warning(f"[ACP] {self.label}: request handler for {method} failed: {e}")
            reply["error"] = {"code": INTERNAL_ERROR, "message": "client error"}
        try:
            self._send(reply)
        except AcpError as e:
            logger.debug(f"[ACP] {self.label}: reply to {method} not sent: {e}")

    def _fail_pending(self, error: AcpError) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for p in pending:
            if not p.event.is_set():
                p.error = error
                p.event.set()


def text_of(content: Any) -> str:
    """The text in an ACP content block, or in a list of them."""
    if isinstance(content, list):
        return "".join(text_of(c) for c in content)
    if not isinstance(content, dict):
        return ""
    if content.get("type") == "text":
        return str(content.get("text") or "")
    if content.get("type") == "content":
        return text_of(content.get("content"))
    return ""
