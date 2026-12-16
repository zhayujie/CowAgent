"""The Chrome start-up waits are durations, so they must not follow the wall clock."""

import time as real_time

from agent.tools.browser.chrome_launcher import ChromeLauncher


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


def _launcher():
    launcher = ChromeLauncher("/usr/bin/true", "/tmp/profile")
    launcher._port = 9222
    return launcher


def test_wait_ready_keeps_polling_after_a_clock_jump(monkeypatch):
    """A forward wall-clock step made the CDP wait give up on its first poll.

    ``_wait_ready`` polls ``/json/version`` until the deadline. With ``time.time()``
    a correction makes the first poll look like the whole ``ready_timeout`` had
    passed, so launching Chrome fails with "Chrome did not expose a CDP endpoint"
    although the browser was still starting.
    """
    launcher = _launcher()
    polls = []

    def not_ready(url, timeout=None):
        polls.append(url)
        raise OSError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", not_ready)
    monkeypatch.setattr("agent.tools.browser.chrome_launcher.time", ForwardJumpClock())

    assert launcher._wait_ready(5) is False
    assert len(polls) > 1, f"gave up after {len(polls)} poll(s), so it followed the wall clock"
