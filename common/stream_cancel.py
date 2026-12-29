"""Close the in-flight provider HTTP connection when a model call is cancelled."""

import socket
import threading
from contextvars import ContextVar

import requests


# Bound only while advancing the synchronous provider generator. Never send
# the event as a provider parameter or store it on a shared model.
stream_cancel = ContextVar("stream_cancel", default=None)


def cancellable_chunks(stream, event):
    if event is None:
        yield from stream
        return
    iterator = iter(stream)
    end = object()
    try:
        while True:
            token = stream_cancel.set(event)
            try:
                chunk = next(iterator, end)
            finally:
                stream_cancel.reset(token)
            if chunk is end:
                if event.is_set():
                    yield None  # Persist partial text on cancelled EOF.
                return
            yield chunk
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            close()


class StreamAdapter(requests.adapters.HTTPAdapter):
    def __init__(self, event):
        super().__init__()
        self.event = event
        self.finished = threading.Event()
        self.sock = None
        self.worker = threading.Thread(target=self._watch, daemon=True)
        self.worker.start()

    def _instrument_pool(self, pool):
        # Each stream owns a private session, including its proxy pools.
        if getattr(pool.ConnectionCls, "stream_adapter", None) is self:
            return pool
        adapter = self

        class Connection(pool.ConnectionCls):
            stream_adapter = adapter

            def connect(self):
                super().connect()
                adapter.sock = self.sock
                if adapter.event.is_set():
                    self.close()
                    raise requests.ConnectionError("Stream cancelled")

        pool.ConnectionCls = Connection
        return pool

    def get_connection_with_tls_context(self, *args, **kwargs):
        return self._instrument_pool(
            super().get_connection_with_tls_context(*args, **kwargs)
        )

    def get_connection(self, *args, **kwargs):
        return self._instrument_pool(super().get_connection(*args, **kwargs))

    def _get_connection(self, *args, **kwargs):
        # Requests 2.32.0 used this private helper before the public
        # get_connection_with_tls_context method replaced it.
        return self._instrument_pool(super()._get_connection(*args, **kwargs))

    def _watch(self):
        # Bound stop latency without changing the provider read timeout.
        while not self.finished.wait(0.05):
            if self.event.is_set():
                sock = self.sock
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass  # Peer closed concurrently.
                return

    def close(self):
        self.finished.set()
        self.worker.join()
        super().close()


def stream_session():
    session = requests.Session()
    event = stream_cancel.get()
    if event is not None:
        if event.is_set():
            raise requests.ConnectionError("Stream cancelled")
        adapter = StreamAdapter(event)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
    return session
