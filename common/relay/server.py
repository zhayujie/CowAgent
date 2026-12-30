"""The relay: a public meeting point for instances and the devices using them.

An instance connects to ``/connect`` with the relay's key and is then reachable
at ``/i/<route>/``, a route only it can claim. Who may use an instance is still
decided by that instance: the relay checks nothing about a request and keeps
nothing of it, but it does see it unencrypted, so it belongs on a machine its
users trust.
"""

import asyncio
import ipaddress
import logging
import ssl
from typing import Dict, Optional

from aiohttp import WSCloseCode, WSMsgType, web

from common.relay import protocol
from common.relay.protocol import Mux, ProtocolError, StreamReset
from common.utils import constant_time_equals

logger = logging.getLogger("cow.relay")

MIN_KEY_LENGTH = 16
HEAD_TIMEOUT_SECONDS = 300
GONE_CHECK_SECONDS = 15


# The reason clients already know for a device that is not there right now.
OFFLINE = (503, "instance_unreachable", "This CowAgent is not connected to the relay")


class _DeviceGone(Exception):
    """The device hung up before its answer was complete."""


def _problem(status: int, reason: str, message: str) -> web.Response:
    # Readable from any page: these replies say nothing about an instance.
    return web.json_response({"status": "error", "reason": reason, "message": message}, status=status,
                             headers={"Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"})


async def _wait(request: web.Request, awaitable, timeout: Optional[float] = None):
    """The result of ``awaitable``, unless the device hangs up meanwhile, which
    otherwise only shows when something is written to it."""
    loop = asyncio.get_event_loop()
    deadline = None if timeout is None else loop.time() + timeout
    waiting = asyncio.ensure_future(awaitable)
    try:
        while True:
            await asyncio.wait({waiting}, timeout=GONE_CHECK_SECONDS)
            if waiting.done():
                return waiting.result()
            if request.transport is None or request.transport.is_closing():
                raise _DeviceGone()
            if deadline is not None and loop.time() >= deadline:
                raise asyncio.TimeoutError()
    finally:
        waiting.cancel()


class RelayServer:
    def __init__(self, key: str, behind_proxy: bool = False):
        if len(key) < MIN_KEY_LENGTH:
            raise ValueError(f"The relay key must have at least {MIN_KEY_LENGTH} characters")
        self._key = key
        self._behind_proxy = behind_proxy
        self._instances: Dict[str, Mux] = {}
        self._devices: set = set()  # Transports of the requests under way.

    def app(self) -> web.Application:
        app = web.Application()
        app.on_shutdown.append(self._hang_up)
        app.router.add_get("/", self._about)
        app.router.add_get(protocol.CONNECT_PATH, self._connect)
        app.router.add_route("*", protocol.ROUTE_PREFIX + "{route}{tail:(/.*)?}", self._forward)
        return app

    def runner(self) -> web.AppRunner:
        # Bodies pass through as they are, compressed or not.
        return web.AppRunner(self.app(), auto_decompress=False, access_log=None)

    async def _hang_up(self, app: web.Application) -> None:
        """Let everyone go at once: these connections never end by themselves."""
        for mux in list(self._instances.values()):
            mux.abort()
            await mux.ws.close(code=WSCloseCode.GOING_AWAY)
        for transport in list(self._devices):
            transport.abort()

    async def _about(self, request: web.Request) -> web.Response:
        return web.json_response({"type": "relay", "protocol": protocol.VERSION})

    def _client_ip(self, request: web.Request) -> str:
        candidate = request.remote or ""
        if self._behind_proxy:
            forwarded = request.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
            candidate = request.headers.get("X-Real-IP", "").strip() or forwarded or candidate
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            return ""

    async def _connect(self, request: web.Request) -> web.StreamResponse:
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or not constant_time_equals(auth[7:].strip(), self._key):
            logger.warning("Refused an instance with a wrong key from %s", self._client_ip(request) or "?")
            return _problem(401, "wrong_key", "The relay key is wrong")
        if request.headers.get(protocol.VERSION_HEADER) != protocol.VERSION:
            return _problem(426, "version", f"This relay speaks protocol {protocol.VERSION}")
        secret = request.headers.get(protocol.INSTANCE_HEADER, "")
        if len(secret) < 32:
            return _problem(400, "invalid", "The instance did not identify itself")
        ws = web.WebSocketResponse(heartbeat=protocol.HEARTBEAT_SECONDS, max_msg_size=protocol.MAX_MESSAGE,
                                   compress=False)
        await ws.prepare(request)
        route = protocol.route_of(secret)
        mux = Mux(ws)
        # The newest connection wins: after a network change the old one may
        # take a while to be noticed as dead.
        previous = self._instances.get(route)
        self._instances[route] = mux
        if previous is not None:
            previous.abort()
            asyncio.ensure_future(previous.ws.close(code=protocol.CLOSE_REPLACED, message=b"replaced"))
        logger.info("Instance %s… connected", route[:8])
        try:
            async for message in ws:
                if message.type != WSMsgType.BINARY:
                    continue
                mux.receive(message.data)
        except ProtocolError as e:
            logger.warning("Instance %s… broke the protocol: %s", route[:8], e)
            await ws.close(code=WSCloseCode.PROTOCOL_ERROR)
        finally:
            if self._instances.get(route) is mux:
                del self._instances[route]
                logger.info("Instance %s… disconnected", route[:8])
            mux.abort()
        return ws

    async def _forward(self, request: web.Request) -> web.StreamResponse:
        route = request.match_info["route"]
        prefix = protocol.ROUTE_PREFIX + route
        # The path as sent: decoding it here would change what it means there.
        if not request.raw_path.startswith(prefix):
            return _problem(404, "not_found", "Not found")
        path = request.raw_path[len(prefix):]
        path = path if path.startswith("/") else "/" + path
        mux = self._instances.get(route)
        if mux is None:
            return _problem(*OFFLINE)
        if len(mux.streams) >= protocol.MAX_STREAMS:
            return _problem(503, "busy", "Too many requests are under way")
        if request.can_read_body and request.content_length is None:
            return _problem(411, "length_required", "The request needs a Content-Length")
        if (request.content_length or 0) > protocol.MAX_BODY:
            return _problem(413, "too_large", "The request is too large")
        try:
            stream = await mux.open({
                "method": request.method,
                "path": path,
                "headers": protocol.request_headers(request.headers.items()),
                "client": self._client_ip(request),
            })
        except StreamReset:
            return _problem(*OFFLINE)
        upload = asyncio.ensure_future(self._upload(request, stream))
        transport = request.transport
        if transport is not None:
            self._devices.add(transport)
        try:
            return await self._answer(request, stream)
        except _DeviceGone:
            return web.Response(status=499)
        finally:
            self._devices.discard(transport)
            upload.cancel()
            await asyncio.gather(upload, return_exceptions=True)
            await stream.close()

    @staticmethod
    async def _upload(request: web.Request, stream) -> None:
        try:
            async for chunk in request.content.iter_chunked(protocol.CHUNK):
                await stream.write(chunk)
            await stream.end()
        except StreamReset:
            pass
        except Exception:
            # The device went away halfway. Never END here: a cut-off upload
            # must not pass for a whole one.
            await stream.close()

    @staticmethod
    async def _answer(request: web.Request, stream) -> web.StreamResponse:
        try:
            head = await _wait(request, stream.head, HEAD_TIMEOUT_SECONDS)
            response = web.StreamResponse(status=int(head["status"]))
        except StreamReset:
            return _problem(502, "interrupted", "The connection to this CowAgent was interrupted")
        except asyncio.TimeoutError:
            return _problem(504, "timeout", "This CowAgent did not answer in time")
        except (KeyError, TypeError, ValueError):
            return _problem(502, "invalid", "This CowAgent gave an invalid answer")
        for name, value in protocol.response_headers(head["headers"]):
            response.headers.add(name, value)
        await response.prepare(request)
        while True:
            try:
                chunk = await _wait(request, stream.read())
            except _DeviceGone:
                return response
            except StreamReset:
                # Cut the connection, or a partial file would pass for a whole one.
                if request.transport is not None:
                    request.transport.close()
                return response
            if chunk is None:
                break
            try:
                await response.write(chunk)
            except (OSError, RuntimeError):
                return response
        await response.write_eof()
        return response


async def serve(host: str, port: int, key: str, ssl_context: Optional[ssl.SSLContext] = None,
                behind_proxy: bool = False) -> None:
    """Run a relay until cancelled."""
    runner = RelayServer(key, behind_proxy).runner()
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port, ssl_context=ssl_context).start()
        logger.info("Relay listening on %s:%s", host, port)
        while True:
            await asyncio.sleep(3600)
    finally:
        await runner.cleanup()
