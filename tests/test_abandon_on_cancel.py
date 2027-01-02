"""A stop does not wait for a blocking read-only tool, and what it does later is dropped."""

import threading
import time

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor
from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.image_search.image_search import ImageSearch
from agent.tools.vision.vision import Vision
from agent.tools.web_fetch.web_fetch import WebFetch
from agent.tools.web_search.web_search import WebSearch


class _SlowTool(BaseTool):
    """Blocks until released, like an HTTP request that cannot be interrupted."""

    name = "slow"
    abandon_on_cancel = True
    params = {"type": "object", "properties": {}}

    def __init__(self, release):
        self.release = release
        self.finished = threading.Event()
        self.seen_cancel_events = []

    def execute(self, params):
        self.release.wait(timeout=30)
        self.finished.set()
        return ToolResult.success("late result")


def _executor(tool, cancel_event, events=None):
    executor = object.__new__(AgentStreamExecutor)
    executor.tools = {tool.name: tool}
    executor.model = None
    executor.agent = None
    executor.cancel_event = cancel_event
    executor.on_event = events.append if events is not None else None
    executor._abandoned_calls = set()
    executor._record_tool_result = lambda *a, **kw: None
    executor._check_consecutive_failures = lambda *a, **kw: (False, None, False, False)
    executor._tool_images = []
    executor._tool_image_paths = set()
    return executor


CALL = {"id": "call_0", "name": "slow", "arguments": {}}


@pytest.fixture
def release():
    event = threading.Event()
    yield event
    event.set()


def test_stop_returns_without_waiting_for_the_call(release):
    cancel = threading.Event()
    tool = _SlowTool(release)
    threading.Timer(0.3, cancel.set).start()

    started = time.time()
    result = _executor(tool, cancel)._run_abandonable(CALL)

    assert time.time() - started < 5
    assert not tool.finished.is_set()
    assert result["status"] == "error" and "discarded" in result["result"]


def test_without_a_stop_the_real_result_comes_back(release):
    threading.Timer(0.1, release.set).start()
    result = _executor(_SlowTool(release), threading.Event())._run_abandonable(CALL)
    assert result["status"] == "success" and result["result"] == "late result"


def test_events_from_an_abandoned_call_are_dropped(release):
    cancel = threading.Event()
    tool = _SlowTool(release)
    events = []
    executor = _executor(tool, cancel, events)
    threading.Timer(0.3, cancel.set).start()

    executor._run_abandonable(CALL)
    before = len(events)
    release.set()
    assert tool.finished.wait(timeout=5)
    time.sleep(0.2)

    assert events[before:] == []


def test_the_shared_tool_is_left_alone(release):
    """The call runs on a copy, so a late finish cannot clear the next run's cancel flag."""
    cancel = threading.Event()
    tool = _SlowTool(release)
    executor = _executor(tool, cancel)
    threading.Timer(0.3, cancel.set).start()
    executor._run_abandonable(CALL)

    tool.cancel_event = "next-run-flag"
    release.set()
    assert tool.finished.wait(timeout=5)
    time.sleep(0.2)
    assert tool.cancel_event == "next-run-flag"


def test_only_tools_that_opt_in_are_abandoned(release):
    tool = _SlowTool(release)
    executor = _executor(tool, threading.Event())
    assert executor._abandon_on_cancel(CALL)
    tool.abandon_on_cancel = False
    assert not executor._abandon_on_cancel(CALL)
    tool.abandon_on_cancel = True
    assert not _executor(tool, None)._abandon_on_cancel(CALL)
    assert not executor._abandon_on_cancel({**CALL, "_parse_error": "bad json"})


@pytest.mark.parametrize("cls", [Vision, WebFetch, WebSearch, ImageSearch])
def test_read_only_network_tools_opt_in(cls):
    assert cls.abandon_on_cancel is True


def test_tools_that_change_things_do_not_opt_in():
    from agent.tools.bash.bash import Bash
    from agent.tools.edit.edit import Edit
    from agent.tools.write.write import Write

    for cls in (Bash, Edit, Write):
        assert cls.abandon_on_cancel is False
