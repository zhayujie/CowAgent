"""The elapsed time of a background job is a duration, so it must not follow the wall clock."""

import time as real_time
from unittest.mock import patch

from agent.tools.bash import background


class ForwardJumpClock:
    """Wall clock jumping an hour forward per read; monotonic advancing a second per read."""

    def __init__(self):
        self._wall = 1_000.0
        self._monotonic = 100.0

    def time(self):
        self._wall += 3_600.0
        return self._wall

    def monotonic(self):
        self._monotonic += 1.0
        return self._monotonic

    def __getattr__(self, name):
        return getattr(real_time, name)


class _Done:
    returncode = 0

    def poll(self):
        return 0


def test_elapsed_is_not_affected_by_a_wall_clock_jump():
    with patch.object(background, "time", ForwardJumpClock()):
        job = background._Job("bash_jump", "echo hi", _Done(), owner=background._owner_key())
        with background._lock:
            background._jobs[job.id] = job
        try:
            status = background.read(job.id)
        finally:
            with background._lock:
                background._jobs.pop(job.id, None)
    assert status is not None
    assert status["elapsed"] == 1.0, status
