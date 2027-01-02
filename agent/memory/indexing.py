"""Opt-in paced background indexing for memory embeddings.

When `memory.index_interval_seconds` maps the active embedding provider to a
positive interval, `MemoryManager.sync_files()` stops embedding the whole
backlog inline: it scans files and hands the work to the per-workspace
`BackgroundIndexer` below. The worker embeds one batch at a time, reserving
the next request start before sending and checkpointing every validated batch
in SQLite (see MemoryStorage.save_pending_embeddings), so a restart resumes
where it stopped and a rate limit is honored without blocking searches.

One indexer exists per workspace database path in the process; triggers from
startup syncs, searches and file writes are coalesced by waking the same
worker thread.
"""

import threading
import time

_UNSET = object()

# Workspace db path -> BackgroundIndexer
_indexers = {}
_indexers_lock = threading.Lock()


class BackgroundIndexer:
    """Worker state for one workspace database."""

    def __init__(self, key: str):
        self.key = key
        self._cond = threading.Condition()
        self._manager = None
        self._thread = None
        self._starting = False
        self._next_at = 0.0
        self._pending_chunks = 0
        self._pending_files = 0
        self._last_error = None
        self._last_batch_at = None
        self._failures = 0

    def trigger(self, manager):
        """Record the manager to use and make sure the worker is running."""
        with self._cond:
            self._manager = manager
            self._cond.notify_all()
            if self._starting or (self._thread is not None and self._thread.is_alive()):
                return
            self._starting = True
        thread = _start_thread(self)
        with self._cond:
            self._starting = False
            self._thread = thread

    def run_once(self):
        """Run one indexing step. Returns (more_work, next_at)."""
        with self._cond:
            manager = self._manager
        if manager is None:
            return False, 0.0
        try:
            more, next_at = manager._paced_index_step()
        except Exception as e:  # a broken/closed manager must not kill the process
            try:
                manager.mark_dirty()
            except Exception:
                pass
            with self._cond:
                self._last_error = f"{type(e).__name__}: {e}"
            return False, 0.0
        with self._cond:
            self._next_at = next_at if more else 0.0
        return more, next_at

    def _loop(self):
        try:
            while True:
                more, next_at = self.run_once()
                if not more:
                    break
                with self._cond:
                    delay = next_at - time.time()
                    if delay > 0:
                        # A new trigger wakes the wait early; the next step
                        # re-checks the persisted deadline before sending.
                        self._cond.wait(timeout=delay)
        finally:
            with self._cond:
                self._thread = None

    def update(self, *, pending_chunks=None, pending_files=None, next_at=None,
               last_error=_UNSET):
        with self._cond:
            if pending_chunks is not None:
                self._pending_chunks = pending_chunks
            if pending_files is not None:
                self._pending_files = pending_files
            if next_at is not None:
                self._next_at = next_at
            if last_error is not _UNSET:
                self._last_error = last_error

    def note_failure(self) -> int:
        """Count a failed request; returns the consecutive failure count."""
        with self._cond:
            self._failures += 1
            return self._failures

    def note_success(self):
        with self._cond:
            self._failures = 0
            self._last_error = None
            self._last_batch_at = time.time()

    def status(self):
        with self._cond:
            return {
                "pending_chunks": self._pending_chunks,
                "pending_files": self._pending_files,
                "next_request_at": self._next_at,
                "next_request_in": max(0.0, self._next_at - time.time()) if self._next_at else 0.0,
                "running": bool(self._thread is not None and self._thread.is_alive()),
                "last_error": self._last_error,
                "last_batch_at": self._last_batch_at,
            }


def _start_thread(indexer):
    """Start the worker thread (patchable seam for tests)."""
    thread = threading.Thread(
        target=indexer._loop, daemon=True, name="memory-background-index"
    )
    thread.start()
    return thread


def _indexer_for(manager) -> BackgroundIndexer:
    key = str(manager.config.get_db_path())
    with _indexers_lock:
        indexer = _indexers.get(key)
        if indexer is None:
            indexer = BackgroundIndexer(key)
            _indexers[key] = indexer
        return indexer


def trigger_background_indexing(manager):
    """Ask the per-workspace worker to continue indexing. Never blocks."""
    _indexer_for(manager).trigger(manager)


def update_status(manager, **fields):
    _indexer_for(manager).update(**fields)


def note_failure(manager) -> int:
    return _indexer_for(manager).note_failure()


def note_success(manager):
    _indexer_for(manager).note_success()


def indexer_status(manager):
    return _indexer_for(manager).status()
