"""The primary retry budget is configurable without changing fallback behavior."""

import threading
from unittest.mock import Mock, patch

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor
from agent.protocol.cancel import AgentCancelledError
from tests.sleep_stub import stub_sleep


def _executor(model, event=None, monkeypatch=None):
    executor = AgentStreamExecutor.__new__(AgentStreamExecutor)
    executor.model = model
    executor.agent = None
    executor.messages = []
    executor.tools = {}
    executor.system_prompt = ""
    executor.cancel_event = event
    monkeypatch.setattr(executor, "_validate_and_fix_messages", lambda: None)
    monkeypatch.setattr(executor, "_prepare_messages", lambda: [])
    monkeypatch.setattr(executor, "_identify_complete_turns", lambda: [])
    monkeypatch.setattr(executor, "_emit_event", lambda *a, **k: None)
    monkeypatch.setattr(executor, "_is_thinking_enabled", lambda: False)
    stub_sleep(monkeypatch)
    return executor


@pytest.mark.parametrize("value", [True, -1, 0.5, "1"])
def test_invalid_retry_budget_falls_back_to_default(monkeypatch, value):
    model = Mock(spec=["call_stream"])
    model.call_stream.side_effect = RuntimeError("HTTP 429 rate limit")
    executor = _executor(model, event=threading.Event(), monkeypatch=monkeypatch)
    executor.cancel_event.wait = Mock()
    with patch("config.conf", return_value={"chat_max_retries": value}):
        with pytest.raises(Exception):
            executor._call_llm_stream(retry_on_empty=False)
    assert model.call_stream.call_count == 4


@pytest.mark.parametrize(
    "config, waits",
    [
        ({}, [30, 45, 60]),
        ({"chat_max_retries": 3}, [30, 45, 60]),
        ({"chat_max_retries": 1}, [30]),
        ({"chat_max_retries": 0}, []),
    ],
)
def test_retry_budget_controls_primary_attempts(monkeypatch, config, waits):
    model = Mock(spec=["call_stream"])
    model.call_stream.side_effect = RuntimeError("HTTP 429 rate limit")
    executor = _executor(model, event=threading.Event(), monkeypatch=monkeypatch)
    waits_seen = []
    executor.cancel_event.wait = waits_seen.append
    with patch("config.conf", return_value=config):
        with pytest.raises(Exception):
            executor._call_llm_stream(retry_on_empty=False)
    assert model.call_stream.call_count == len(waits) + 1
    assert waits_seen == waits


def test_explicit_retry_budget_overrides_config(monkeypatch):
    model = Mock(spec=["call_stream"])
    model.call_stream.side_effect = RuntimeError("HTTP 429 rate limit")
    executor = _executor(model, monkeypatch=monkeypatch)
    with patch("config.conf", return_value={"chat_max_retries": "invalid"}):
        with pytest.raises(Exception):
            executor._call_llm_stream(retry_on_empty=False, max_retries=0)
    assert model.call_stream.call_count == 1


def test_cancel_during_backoff_prevents_another_attempt(monkeypatch):
    event = threading.Event()
    event.wait = Mock(side_effect=lambda seconds: event.set())
    model = Mock(spec=["call_stream"])
    model.call_stream.side_effect = RuntimeError("HTTP 429 rate limit")
    executor = _executor(model, event=event, monkeypatch=monkeypatch)
    with patch("config.conf", return_value={}):
        with pytest.raises(AgentCancelledError):
            executor._call_llm_stream(retry_on_empty=False)
    event.wait.assert_called_once_with(30)
    model.call_stream.assert_called_once()
