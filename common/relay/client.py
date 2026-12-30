"""Keeps this instance reachable through a relay.

One outbound WebSocket carries the requests of every device; each is answered
from this machine's own web console, so nothing about the console changes and
no port has to be open. What comes in this way is marked as forwarded, which
keeps it from being taken for a request made on this machine.
"""

import asyncio
import ipaddress
import json
import random
import threading
from typing import Callable, Optional

from common.log import logger
from common.relay import protocol
from common.relay.protocol import Mux, ProtocolError, StreamReset

FIRST_RETRY_SECONDS = 1
MAX_RETRY_SECONDS = 60
# A connection that held this long was a good one: the next failure starts over.
SETTLED_SECONDS = 60


class RelayClient:
    """``local_url`` gives the console's address, which can change while
    running; ``allowed`` whether requests may be let in right now."""

    def __init__(self, relay_url: str, key: str, instance_secret: str,
                 local_url: Callable[[], str], allowed: Callable[[], bool]):
        self._relay_url = relay_url.rstrip("/")
        self._key = key
        self._secret = instance_secret
        self._local_url = local_url
        self._allowed = allowed
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._task: Optional["asyncio.Task"] = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._stopped = False
        self.connected = False
        self.public_url = f"{self._relay_url}{protocol.ROUTE_PREFIX}{protocol.route_of(instance_secret)}"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="relay-client")
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        with self._lock:
            self._stopped = True
            if self._loop is not None and self._task is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            with self._lock:
                if self._stopped:
                    return
                self._loop, self._task = loop, loop.create_task(self._keep_connected())
            loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[Relay] Stopped: {e}", exc_info=True)
        finally:
            self.connected = False
            with self._lock:
                self._loop = self._task = None
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    async def _keep_connected(self) -> None:
        import aiohttp

        loop = asyncio.get_event_loop()
        delay = FIRST_RETRY_SECONDS
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=15),
            cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
            connector=aiohttp.TCPConnector(limit=0),
        ) as local:
            while True:
                began = loop.time()
                # Trying again soon would not help.
                hopeless = False
                try:
                    code = await self._session(local)
                    reason = f"closed with code {code}"
                    if code == protocol.CLOSE_REPLACED:
                        reason = "another process connected with this instance's identity"
                        hopeless = True
                except aiohttp.WSServerHandshakeError as e:
                    reason = {401: "the relay refused relay_key",
                              426: "the relay runs an incompatible version"}.get(e.status, f"HTTP {e.status}")
                    hopeless = e.status in (400, 401, 426)
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ProtocolError) as e:
                    reason = str(e) or type(e).__name__
                finally:
                    self.connected = False
                if hopeless:
                    delay = MAX_RETRY_SECONDS
                elif loop.time() - began > SETTLED_SECONDS:
                    delay = FIRST_RETRY_SECONDS
                logger.warning(f"[Relay] Not connected ({reason}), trying again in {delay}s")
                # Spread out, so a restarted relay is not met by everyone at once.
                await asyncio.sleep(delay * random.uniform(0.75, 1.25))
                delay = min(delay * 2, MAX_RETRY_SECONDS)

    async def _session(self, local) -> Optional[int]:
        """One connection to the relay, from handshake to close."""
        import aiohttp

        tasks = set()
        headers = {
            "Authorization": f"Bearer {self._key}",
            protocol.VERSION_HEADER: protocol.VERSION,
            protocol.INSTANCE_HEADER: self._secret,
        }
        # A session of its own: the relay may be behind the system's proxy,
        # the console never is.
        async with aiohttp.ClientSession(trust_env=True,
                                         timeout=aiohttp.ClientTimeout(total=None, sock_connect=15)) as remote:
            connecting = remote.ws_connect(
                self._relay_url + protocol.CONNECT_PATH, headers=headers,
                heartbeat=protocol.HEARTBEAT_SECONDS, max_msg_size=protocol.MAX_MESSAGE)
            # Not ``async with``: aiohttp before 3.10 does not support it here.
            ws = await asyncio.wait_for(connecting, 30)
            try:
                def on_open(stream, head):
                    task = asyncio.ensure_future(self._answer(local, mux, stream, head))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)

                mux = Mux(ws, on_open)
                self.connected = True
                logger.info(f"[Relay] Connected, other devices reach this one at {self.public_url}")
                try:
                    async for message in ws:
                        if message.type == aiohttp.WSMsgType.BINARY:
                            mux.receive(message.data)
                finally:
                    mux.abort()
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                return ws.close_code
            finally:
                await ws.close()

    async def _answer(self, local, mux: Mux, stream, head: dict) -> None:
        """Pass one request to the console and its reply back."""
        import aiohttp

        started = False
        try:
            if not self._allowed():
                started = True
                await self._refuse(mux, stream, 503, "password_required",
                                   "Set web_password to use this CowAgent through a relay")
                return
            path = str(head.get("path") or "")
            if not path.startswith("/"):
                raise ProtocolError("malformed path")
            async with self._request(local, stream, head, path) as response:
                started = True
                await mux.send_head(stream, {
                    "status": response.status,
                    "headers": protocol.response_headers(response.headers.items()),
                })
                async for chunk in response.content.iter_any():
                    await stream.write(chunk)
                await stream.end()
        except StreamReset:
            pass
        except (aiohttp.ClientError, OSError, ValueError, ProtocolError) as e:
            logger.warning(f"[Relay] A request could not be answered: {type(e).__name__}")
            if not started:
                try:
                    await self._refuse(mux, stream, 502, "unavailable", "The web console did not answer")
                except StreamReset:
                    pass
        finally:
            await stream.close()

    def _request(self, local, stream, head: dict, path: str):
        from yarl import URL

        # The relay filtered these as well, but what makes a request count as
        # coming from this machine is not left to the other side.
        headers = protocol.request_headers(head["headers"])
        client = _ip_or_unknown(head.get("client"))
        headers += [("X-Real-IP", client), ("X-Forwarded-For", client)]
        length = next((value for name, value in headers if name.lower() == "content-length"), "0")
        return local.request(
            str(head.get("method") or "GET"), URL(self._local_url() + path, encoded=True),
            headers=headers, data=_body(stream) if length != "0" else None,
            allow_redirects=False,
            # This very process, under a certificate made out to another name.
            ssl=False,
            skip_auto_headers=("User-Agent", "Accept", "Accept-Encoding", "Content-Type"))

    @staticmethod
    async def _refuse(mux: Mux, stream, status: int, reason: str, message: str) -> None:
        body = json.dumps({"status": "error", "reason": reason, "message": message}).encode("utf-8")
        await mux.send_head(stream, {"status": status, "headers": [
            ("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body)))]})
        await stream.write(body)
        await stream.end()


async def _body(stream):
    while True:
        chunk = await stream.read()
        if chunk is None:
            return
        yield chunk


def _ip_or_unknown(value) -> str:
    """Never empty: the header it goes into marks the request as forwarded."""
    try:
        return str(ipaddress.ip_address(str(value)))
    except ValueError:
        return "0.0.0.0"
