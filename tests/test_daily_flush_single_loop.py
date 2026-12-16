"""Regression test for the nightly memory flush surviving reset_bot().

reset_bot() builds a new bridge and a new AgentInitializer. The flush loop must
stay single per process and flush through the latest initializer, otherwise the
stale bridge keeps being flushed and a second loop fires the same night.
"""

import threading
from types import SimpleNamespace

import pytest

from bridge import agent_initializer
from bridge.agent_initializer import AgentInitializer


class _StopLoop(BaseException):
    pass


@pytest.fixture
def fresh_flush_state(monkeypatch):
    monkeypatch.setattr(AgentInitializer, "_daily_flush_started", False)
    monkeypatch.setattr(AgentInitializer, "_daily_flush_initializer", None)


def test_one_loop_flushes_through_the_latest_initializer(fresh_flush_state, monkeypatch):
    threads = []

    class FakeThread:
        def __init__(self, target, daemon):
            self.target = target
            threads.append(self)

        def start(self):
            pass

    monkeypatch.setattr(threading, "Thread", FakeThread)

    flushed = []
    monkeypatch.setattr(AgentInitializer, "_flush_all_agents", lambda self: flushed.append(self))

    old = AgentInitializer(bridge=None, agent_bridge=SimpleNamespace())
    new = AgentInitializer(bridge=None, agent_bridge=SimpleNamespace())
    old._start_daily_flush_timer()
    new._start_daily_flush_timer()

    assert len(threads) == 1

    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 1:
            raise _StopLoop

    monkeypatch.setattr(agent_initializer, "time", SimpleNamespace(sleep=fake_sleep))

    with pytest.raises(_StopLoop):
        threads[0].target()

    assert flushed == [new]
