"""The guest share stream's idle limit is a duration, so it must not follow the wall clock."""

import time as real_time

from channel.web.core import guest_pages as pages


class ForwardJumpClock:
    """Wall clock jumping an hour forward per read; monotonic advancing a millisecond per read."""

    def __init__(self):
        self._wall = 1_000.0
        self._monotonic = 0.0

    def time(self):
        self._wall += 3_600.0
        return self._wall

    def monotonic(self):
        self._monotonic += 0.001
        return self._monotonic

    def sleep(self, seconds):
        pass

    def __getattr__(self, name):
        return getattr(real_time, name)


def test_the_guest_stream_keeps_polling_after_a_clock_jump(monkeypatch):
    """A forward wall-clock step ended the share stream before it yielded anything.

    ``GuestPages.stream`` waits up to ``idle_timeout`` between events:
    ``deadline = time.time() + idle_timeout`` with ``while time.time() < deadline``.
    A clock correction makes the first check fail, so an open share tab stops
    receiving the run's events.
    """
    run = pages.GuestRun(request_id="r-1", slug="s", session_id="sid")
    run.publish({"type": "delta", "content": "hello"})
    run.publish({"type": "stream_end"})
    monkeypatch.setattr(pages, "time", ForwardJumpClock())

    chunks = list(pages.GuestPages.stream(run, 0, idle_timeout=600))

    assert chunks, "the stream returned no chunks after a wall-clock jump"
    assert any(b'"delta"' in chunk for chunk in chunks), chunks
    assert any(b'"stream_end"' in chunk for chunk in chunks), chunks
