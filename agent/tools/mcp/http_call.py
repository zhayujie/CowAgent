"""Interrupt only the HTTP exchange belonging to a stopped MCP tool call."""

import queue
import socket
import threading
import time
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar


# Shared clients serve several sessions. Keep the signal local to this call,
# including a possible retry, never on the client or its long-lived SSE stream.
_current = ContextVar("mcp_http_call", default=None)
_POLL = 0.1
# Keep the old connection and loader timeouts. A tool may stay silent
# until it finishes, so use the server timeout for waiting for its reply.
_POST_TIMEOUT = 30


class _PostHandler(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    def __init__(self, cancel):
        super().__init__()
        self.cancel = cancel
        self.finished = threading.Event()
        self.sock = None

    def do_open(self, http_class, req, **kwargs):
        handler = self

        class Connection(http_class):
            def connect(self):
                handler.check()
                # Preserve the old connection cap. Only the reply needs the
                # longer tool timeout. Do not send if stopped during connect.
                self.timeout = min(req.timeout, _POST_TIMEOUT)
                super().connect()
                handler.sock = self.sock
                handler.check()
                self.sock.settimeout(req.timeout)

        return super().do_open(Connection, req, **kwargs)

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError("MCP tool call cancelled")

    def watch(self):
        while not self.finished.wait(_POLL):
            if self.cancel.is_set():
                # Wake both getresponse() and body reads. The caller still
                # owns the request and closes the response in the usual way.
                sock = self.sock
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                return


@contextmanager
def interruptible_post(cancel):
    if cancel is None:
        yield
        return
    handler = _PostHandler(cancel)
    handler.check()
    watcher = threading.Thread(target=handler.watch, name="mcp-post-stop", daemon=True)
    watcher.start()
    previous = _current.set(handler)
    try:
        yield
    finally:
        _current.reset(previous)
        handler.finished.set()
        watcher.join()
        handler.sock = None
        handler.check()


def check_stopped():
    handler = _current.get()
    if handler is not None:
        handler.check()


def open_post(client, req, message):
    if message.get("method") != "tools/call":
        return urllib.request.urlopen(req, timeout=_POST_TIMEOUT)
    timeout = client._timeout
    handler = _current.get()
    if handler is None:
        return urllib.request.urlopen(req, timeout=timeout)
    handler.check()
    return urllib.request.build_opener(handler).open(req, timeout=timeout)


def post_reply(req, timeout):
    """Answer a server request within the time left on its open event stream."""
    if timeout <= 0:
        raise TimeoutError("MCP stream timed out before replying to the server")
    handler = _current.get()
    # Stop must interrupt the reply POST, then the original stream again.
    stream_socket = handler.sock if handler else None
    try:
        send = urllib.request.build_opener(handler).open if handler else urllib.request.urlopen
        with send(req, timeout=min(timeout, _POST_TIMEOUT)):
            pass  # 202 Accepted, no JSON-RPC message to read
    finally:
        if handler:
            handler.sock = stream_socket
            handler.check()


def wait_for_event(waiter, timeout):
    handler = _current.get()
    if handler is None:
        return waiter.get(timeout=timeout)
    deadline = time.monotonic() + timeout
    while True:
        handler.check()
        try:
            return waiter.get(timeout=min(timeout, _POLL))
        except queue.Empty:
            timeout = deadline - time.monotonic()
            if timeout <= 0:
                raise
