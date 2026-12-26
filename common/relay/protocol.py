"""Many HTTP exchanges over one WebSocket between a relay and an instance.

Every binary message is a frame: a type byte, a 4-byte stream id and a payload.
The relay opens a stream per HTTP request with ``OPEN`` (the request head) and
the instance answers it with ``HEAD`` (status and headers). Bodies travel both
ways as ``DATA`` closed by ``END``, and ``RESET`` abandons a stream.

One reader serves all streams, so it must never wait for a slow one. Each side
may therefore only have ``WINDOW`` unread bytes under way per stream, and gets
to send more as the other reads (``CREDIT``). A phone on a slow network holds up
its own download and nothing else.
"""

import asyncio
import hashlib
import ipaddress
import json
import struct
from collections import deque
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

VERSION = "1"
VERSION_HEADER = "X-Cow-Relay-Version"
INSTANCE_HEADER = "X-Cow-Relay-Instance"
CONNECT_PATH = "/connect"
ROUTE_PREFIX = "/i/"

# Close codes the relay gives a reason with.
CLOSE_REPLACED = 4001

OPEN, HEAD, DATA, END, RESET, CREDIT = range(1, 7)

CHUNK = 64 * 1024
WINDOW = 1024 * 1024
HEARTBEAT_SECONDS = 20
MAX_STREAMS = 48
# As much as the web console takes itself.
MAX_BODY = 512 * 1024 * 1024
MAX_MESSAGE = 1024 * 1024

_HEADER = struct.Struct("!BI")
_CREDIT = struct.Struct("!I")

_HOP_BY_HOP = frozenset((
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection",
    "te", "trailer", "transfer-encoding", "upgrade",
))
# Who is calling is for the relay to say. The cookie is left out because all
# instances behind a relay share its origin: a browser would hand one
# instance's session to another. Clients send their token in a header.
_NOT_FORWARDED = frozenset((
    "cookie", "expect", "forwarded", "x-real-ip", "x-cow-local-key", "x-cow-desktop-token",
))


class StreamReset(Exception):
    """The other side abandoned the stream, or the connection is gone."""


class ProtocolError(Exception):
    pass


def route_of(instance_secret: str) -> str:
    """The public route of an instance. Derived from its secret, so an address
    that was handed out can only be served by the instance it belongs to."""
    return hashlib.sha256(b"cow-relay-route:" + instance_secret.encode("utf-8")).hexdigest()[:32]


def _connection_named(headers: Iterable[Tuple[str, str]]) -> set:
    return {part.strip().lower() for name, value in headers if name.lower() == "connection"
            for part in value.split(",")}


def request_headers(headers: Iterable[Tuple[str, str]]) -> List[Tuple[str, str]]:
    headers = list(headers)
    dropped = _HOP_BY_HOP | _NOT_FORWARDED | _connection_named(headers)
    # WSGI reads "_" and "-" in a header name as the same thing.
    return [(name, value) for name, value in headers
            if name.lower().replace("_", "-") not in dropped
            and not name.lower().replace("_", "-").startswith("x-forwarded-")]


def response_headers(headers: Iterable[Tuple[str, str]]) -> List[Tuple[str, str]]:
    headers = list(headers)
    dropped = _HOP_BY_HOP | {"set-cookie"} | _connection_named(headers)
    return [(name, value) for name, value in headers if name.lower() not in dropped]


def is_private_host(host: str) -> bool:
    """Whether plain HTTP to ``host`` stays off the public internet."""
    host = (host or "").strip("[]").lower()
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".internal", ".home.arpa", ".localhost"))


def relay_url_problem(url: str) -> str:
    """Why ``url`` cannot be used as a relay address, or ''."""
    try:
        parts = urlsplit(url)
        _ = parts.port  # Raises on a malformed one.
    except ValueError:
        return "it is not a valid address"
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "it must start with https://"
    if parts.username or parts.password or parts.query or parts.fragment:
        return "it must not contain credentials, a query or a fragment"
    if parts.scheme == "http" and not is_private_host(parts.hostname):
        return "a relay on the internet must be reached over https://"
    return ""


class Stream:
    """One HTTP exchange. ``read`` and ``write`` wait for the other side."""

    def __init__(self, mux: "Mux", stream_id: int):
        self.id = stream_id
        self.head: "asyncio.Future" = asyncio.get_event_loop().create_future()
        self._mux = mux
        self._chunks: deque = deque()
        self._unread = 0
        self._to_credit = 0
        self._credit = WINDOW
        self._readable = asyncio.Event()
        self._writable = asyncio.Event()
        self._writable.set()
        self._reset = False
        self._ended_in = False
        self._ended_out = False

    async def read(self) -> Optional[bytes]:
        """The next piece of the body, or None at its end."""
        while not self._chunks:
            if self._reset:
                raise StreamReset()
            if self._ended_in:
                return None
            self._readable.clear()
            await self._readable.wait()
        chunk = self._chunks.popleft()
        self._unread -= len(chunk)
        self._to_credit += len(chunk)
        if self._to_credit >= WINDOW // 4 and not self._ended_in:
            credit, self._to_credit = self._to_credit, 0
            await self._mux.send(CREDIT, self.id, _CREDIT.pack(credit))
        return chunk

    async def write(self, data: bytes) -> None:
        view = memoryview(data)
        while len(view):
            while self._credit <= 0 and not self._reset:
                self._writable.clear()
                await self._writable.wait()
            if self._reset:
                raise StreamReset()
            piece = view[:min(CHUNK, self._credit)]
            self._credit -= len(piece)
            await self._mux.send(DATA, self.id, bytes(piece))
            view = view[len(piece):]

    async def end(self) -> None:
        if self._reset:
            raise StreamReset()
        self._ended_out = True
        await self._mux.send(END, self.id)

    async def close(self) -> None:
        """Forget the stream, telling the other side unless both are done."""
        if self._mux.streams.pop(self.id, None) is None:
            return
        finished = self._ended_in and self._ended_out
        self.abort()
        if not finished:
            try:
                await self._mux.send(RESET, self.id)
            except StreamReset:
                pass

    def abort(self) -> None:
        self._reset = True
        self._readable.set()
        self._writable.set()
        if not self.head.done():
            self.head.set_exception(StreamReset())
            self.head.exception()  # Nobody may be waiting for it.

    def _receive(self, kind: int, payload: bytes) -> None:
        if kind == DATA:
            self._unread += len(payload)
            if self._ended_in or self._unread > WINDOW:
                raise ProtocolError("body data beyond what was allowed")
            if payload:
                self._chunks.append(payload)
                self._readable.set()
        elif kind == END:
            self._ended_in = True
            self._readable.set()
        elif kind == CREDIT:
            self._credit += _CREDIT.unpack(payload)[0]
            self._writable.set()
        elif kind == HEAD:
            if not self.head.done():
                self.head.set_result(_decode_head(payload))
        elif kind == RESET:
            self._mux.streams.pop(self.id, None)
            self.abort()


class Mux:
    """The streams of one WebSocket connection."""

    def __init__(self, ws, on_open=None):
        self.ws = ws
        self._on_open = on_open
        self._next_id = 0
        self.streams: Dict[int, Stream] = {}

    async def send(self, kind: int, stream_id: int, payload: bytes = b"") -> None:
        if self.ws.closed:
            raise StreamReset()
        try:
            await self.ws.send_bytes(_HEADER.pack(kind, stream_id) + payload)
        except (OSError, RuntimeError) as e:
            raise StreamReset() from e

    async def open(self, head: dict) -> Stream:
        self._next_id = self._next_id % 0xFFFFFFFF + 1
        stream = self.streams[self._next_id] = Stream(self, self._next_id)
        try:
            await self.send(OPEN, stream.id, _encode_head(head))
        except BaseException:
            self.streams.pop(stream.id, None)
            raise
        return stream

    async def send_head(self, stream: Stream, head: dict) -> None:
        await self.send(HEAD, stream.id, _encode_head(head))

    def receive(self, message: bytes) -> None:
        """Take one message in. Never waits."""
        try:
            kind, stream_id = _HEADER.unpack_from(message)
            payload = message[_HEADER.size:]
            if kind == OPEN and self._on_open:
                if stream_id in self.streams or len(self.streams) >= MAX_STREAMS:
                    raise ProtocolError("unexpected stream")
                stream = self.streams[stream_id] = Stream(self, stream_id)
                self._on_open(stream, _decode_head(payload))
                return
            stream = self.streams.get(stream_id)
            # Frames may still be on their way to a stream closed here.
            if stream is not None:
                stream._receive(kind, payload)
        except (struct.error, ValueError, TypeError) as e:
            raise ProtocolError(str(e)) from e

    def abort(self) -> None:
        streams, self.streams = self.streams, {}
        for stream in streams.values():
            stream.abort()


def _encode_head(head: dict) -> bytes:
    return json.dumps(head).encode("utf-8")


def _decode_head(payload: bytes) -> dict:
    head = json.loads(payload.decode("utf-8"))
    if not isinstance(head, dict):
        raise ProtocolError("malformed head")
    head["headers"] = [(str(name), str(value)) for name, value in head.get("headers") or []]
    return head
