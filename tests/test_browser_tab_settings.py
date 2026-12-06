"""Tab limit / idle timeout resolution, and the idle timer honouring a person at the window."""

import time

import pytest

from agent.tools.browser import browser_settings
from agent.tools.browser.browser_service import BrowserService
from common.runtime_identity import RuntimeIdentity, use_identity


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(browser_settings, "is_container_runtime", lambda: False)
    monkeypatch.setattr(browser_settings, "live_config", lambda: {})


@pytest.mark.parametrize("deployment,cloud,container", [
    ("source", False, False), ("desktop", False, False),
    ("docker", False, True), ("managed", False, True), ("source", True, True),
])
def test_containers_are_detected_by_deployment_or_cloud_id(monkeypatch, deployment, cloud, container):
    monkeypatch.setattr(browser_settings, "deployment", lambda: deployment)
    monkeypatch.setattr(browser_settings, "is_cloud_deployment", lambda: cloud)
    assert browser_settings.is_container_runtime() is container


def test_defaults_follow_the_deployment(monkeypatch):
    monkeypatch.setattr(browser_settings, "live_config", lambda: {})
    monkeypatch.setattr(browser_settings, "is_container_runtime", lambda: True)
    assert (browser_settings.max_tabs(), browser_settings.idle_timeout()) == (1, 300)
    monkeypatch.setattr(browser_settings, "is_container_runtime", lambda: False)
    assert (browser_settings.max_tabs(), browser_settings.idle_timeout()) == (10, 1800)


def test_the_running_config_wins_over_the_tool_config(monkeypatch, local):
    monkeypatch.setattr(browser_settings, "live_config", lambda: {"max_tabs": 3, "idle_timeout": 0})
    assert browser_settings.max_tabs({"max_tabs": 7}) == 3
    assert browser_settings.idle_timeout({"idle_timeout": 99}) == 0


def test_invalid_values_fall_back_instead_of_breaking_the_tool(monkeypatch, local):
    monkeypatch.setattr(browser_settings, "live_config", lambda: {"max_tabs": "lots", "idle_timeout": -5})
    assert browser_settings.max_tabs({"max_tabs": 4}) == 4
    assert browser_settings.idle_timeout() == 1800


@pytest.mark.parametrize("value,parsed", [
    (1, 1), ("6", 6), (6.0, 6), (50, 50), (0, None), (51, None), (2.5, None), (True, None), (None, None),
])
def test_max_tabs_parsing(value, parsed):
    assert browser_settings.parse_max_tabs(value) == parsed


@pytest.mark.parametrize("value,parsed", [
    (0, 0.0), ("90", 90.0), (86400, 86400.0), (-1, None), (86401, None), (float("nan"), None), (False, None),
])
def test_idle_timeout_parsing(value, parsed):
    assert browser_settings.parse_idle_timeout(value) == parsed


def _idle_service(timeout, agent_ago, human_ago):
    service = BrowserService.__new__(BrowserService)
    service._idle_timeout = timeout
    service._idle_timer = None
    now = time.time()
    service._last_agent_activity = now - agent_ago
    service._last_human_input = lambda: (now - human_ago) if human_ago is not None else 0.0
    service.armed = []
    service.closed = []
    service._arm_idle_timer = lambda delay: service.armed.append(delay)
    service.close = lambda: service.closed.append(True)
    return service


def test_recent_human_input_postpones_the_shutdown(local):
    service = _idle_service(timeout=60, agent_ago=100, human_ago=10)
    service._on_idle_timeout()
    assert service.closed == []
    assert service.armed and 45 < service.armed[0] <= 50


def test_human_input_from_any_point_in_the_window_counts(local):
    # A person who stepped in mid-window and then paused still extends it.
    service = _idle_service(timeout=60, agent_ago=61, human_ago=40)
    service._on_idle_timeout()
    assert service.closed == [] and 15 < service.armed[0] <= 20


def test_no_activity_for_the_whole_window_closes_the_browser(local):
    service = _idle_service(timeout=60, agent_ago=61, human_ago=None)
    service._on_idle_timeout()
    assert service.closed == [True] and service.armed == []


def test_a_timeout_switched_off_while_armed_never_closes(monkeypatch, local):
    monkeypatch.setattr(browser_settings, "live_config", lambda: {"idle_timeout": 0})
    service = _idle_service(timeout=60, agent_ago=1000, human_ago=None)
    service._on_idle_timeout()
    assert service.closed == [] and service.armed == []


def test_a_headless_browser_is_not_asked_for_human_input():
    service = BrowserService.__new__(BrowserService)
    service._headless = True
    assert service._last_human_input() == 0.0


def test_notices_reach_only_their_own_conversation():
    service = BrowserService.__new__(BrowserService)
    import threading
    service._notices, service._notices_lock = {}, threading.Lock()
    service._add_notice(":a", "for a")
    with use_identity(RuntimeIdentity(session_id="b")):
        assert service.take_notices() == []
    with use_identity(RuntimeIdentity(session_id="a")):
        assert service.take_notices() == ["for a"]
        assert service.take_notices() == []
