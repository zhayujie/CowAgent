"""One demand-driven indexing worker per workspace database in this process."""
import threading
import time
import weakref
from contextlib import contextmanager

from common.log import logger


class IndexScheduler:
    _instances = weakref.WeakValueDictionary()
    _lock = threading.Lock()

    @classmethod
    def for_database(cls, path):
        key = str(path.resolve())
        with cls._lock:
            scheduler = cls._instances.get(key)
            if scheduler is None:
                scheduler = cls._instances[key] = cls()
            return scheduler

    def __init__(self):
        self.changed = threading.Condition()
        self.rebuilding = False
        self.requesters = weakref.WeakSet()
        self.backoff = 1
        self.worker = self.active = self.pending = None
        self.scope = None
        self.retry_at = self.next_batch = 0
        self.remaining = None
        self.state = "idle"

    def request(self, manager):
        with self.changed:
            if manager._closed:
                return
            manager._dirty = True
            self.requesters.add(manager)
            self.pending = manager
            if self.worker is None:
                self.state = "queued"
                self.worker = threading.Thread(target=self._run, name="memory-sync", daemon=True)
                self.worker.start()
            self.changed.notify_all()

    def close(self, manager):
        with self.changed:
            manager._closed = True
            self.requesters.discard(manager)
            if self.pending is manager:
                # A short-lived session must not strand another session's retry.
                self.pending = next((m for m in self.requesters
                                     if m._index_scope == manager._index_scope), None)
            self.changed.notify_all()
            self.changed.wait_for(lambda: self.active is not manager)

    @contextmanager
    def rebuild(self):
        # Give manual rebuilds priority over pacing waits. A request already
        # on the wire may finish, but never publish it over the rebuild.
        with self.changed:
            self.changed.wait_for(lambda: not self.rebuilding)
            self.rebuilding = True
            self.changed.notify_all()
            self.changed.wait_for(lambda: self.active is None)
        try:
            yield
            with self.changed:
                self.retry_at = 0
                self.backoff = 1
                if self.worker is None:
                    self.state = "idle"
        finally:
            with self.changed:
                self.rebuilding = False
                self.changed.notify_all()

    def status(self, scope):
        with self.changed:
            if self.pending and self.pending._index_scope == scope and scope != self.scope:
                return {"state": "queued", "remaining": None, "retry_in": 0}
            if scope != self.scope:
                return {"state": "idle", "remaining": None, "retry_in": 0}
            return {
                "state": self.state,
                "remaining": self.remaining,
                "retry_in": max(0, self.retry_at - time.time()),
            }

    def _wait(self, seconds):
        self.changed.wait(min(seconds, threading.TIMEOUT_MAX))

    def interrupted(self):
        with self.changed:
            return (self.active._closed or self.rebuilding
                    or (self.pending and self.pending._index_scope != self.scope))

    def before_batch(self, remaining):
        # The wall-clock deadline survives restarts, the monotonic one
        # protects requests in this process from a forward clock adjustment.
        key = "index_not_before:" + self.scope
        deadline = float(self.active.storage.get_meta(key) or 0)
        with self.changed:
            self.remaining = remaining
            while not self.interrupted():
                delay = max(deadline - time.time(), self.next_batch - time.monotonic())
                if delay <= 0:
                    break
                self.state = "pacing"
                self._wait(delay)
            else:
                raise InterruptedError
            self.state = "running"

    def reserve_batch(self):
        # A crash in the HTTP call must not release the reserved slot.
        interval = self.active.embedding_provider.index_interval
        self.active.storage.set_meta("index_not_before:" + self.scope, str(time.time() + interval))
        self.next_batch = time.monotonic() + interval

    def _run(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda: not self.rebuilding)
                manager = self.pending
                if manager is None:
                    self.requesters.clear()
                    self.worker = None
                    self.remaining = None
                    self.retry_at = 0
                    if self.state != "failed":
                        self.state = "idle"
                    return
                if self.scope != manager._index_scope:
                    self.scope = manager._index_scope
                    self.retry_at = self.next_batch = 0
                    self.backoff = 1
                    self.remaining = None
                delay = self.retry_at - time.time()
                if delay > 0:
                    self.state = "cooldown"
                    self._wait(delay)
                    continue
                self.active, self.pending = manager, None
                self.state = "running"
                self.retry_at = 0
            try:
                manager._sync_files()
            except InterruptedError:
                # A rebuild, scope switch or close interrupted a pacing wait.
                manager._dirty = True
            except Exception as exc:
                logger.warning("[MemoryManager] Background indexing failed (%s)", type(exc).__name__)
                manager._dirty = True
            finally:
                with self.changed:
                    self.active = None
                    if not manager._dirty:
                        self.backoff = 1
                        if self.pending is None:
                            for requester in self.requesters:
                                if requester._index_scope == self.scope:
                                    requester._dirty = False
                            self.requesters.clear()
                    elif not manager._closed:
                        if manager._retry_at is not None:
                            self.retry_at = manager._retry_at
                            self.pending = self.pending or manager
                        elif self.rebuilding:
                            self.pending = self.pending or manager
                        else:
                            self.state = "failed"
                    self.changed.notify_all()
