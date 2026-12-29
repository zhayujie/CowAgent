"""A run that fails because the model could not be reached, or because of the
account (balance, key, model name), stays in the Agent's history, so a
follow-up ("go on") carries it on. A request the provider rejected is still
dropped, so it cannot fail every turn after it."""

import threading

import pytest

import agent.protocol.agent as agent_mod
from agent.protocol.agent import Agent
from agent.protocol.agent_stream import AgentStreamExecutor
from tests.sleep_stub import stub_sleep
from tests.test_llm_unreachable_no_retry import LOOKUP_FAILED, READ_TIMEOUT, _executor, _Model

BAD_REQUEST = "Error code: 400 - content rejected by the provider's policy (Status: 400)"


@pytest.mark.parametrize("error, chain", [
    (LOOKUP_FAILED, ()),
    (READ_TIMEOUT, ()),
    ("Rate limit reached (Status: 429)", ()),
    (LOOKUP_FAILED, ({"provider": "openai", "model": "backup-1"},)),
])
def test_an_outage_marks_the_run_as_keep_failed_run(monkeypatch, error, chain):
    executor = _executor(_Model(error, chain=chain), monkeypatch)
    with pytest.raises(Exception):
        executor._call_llm_stream(retry_on_empty=False)
    assert executor.keep_failed_run


@pytest.mark.parametrize("error", [
    "Your credit balance is too low to access the Anthropic API. (Status: 400, Code: , Type: )",
    "Error code: 402 - Insufficient Balance (Status: 402)",
    "Error code: 401 - invalid x-api-key (Status: 401)",
    "Error code: 404 - model_not_found (Status: 404)",
])
def test_an_account_error_keeps_the_failed_run(monkeypatch, error):
    executor = _executor(_Model(error), monkeypatch)
    with pytest.raises(Exception):
        executor._call_llm_stream(retry_on_empty=False)
    assert executor.keep_failed_run


@pytest.mark.parametrize("error", [BAD_REQUEST, "Error code: 403 - flagged by moderation (Status: 403)"])
def test_a_rejected_request_is_dropped(monkeypatch, error):
    executor = _executor(_Model(error), monkeypatch)
    with pytest.raises(Exception):
        executor._call_llm_stream(retry_on_empty=False)
    assert not executor.keep_failed_run


class _FailingExecutor:
    run_start_index = AgentStreamExecutor.run_start_index

    def __init__(self, *, messages, transient, **_):
        self.messages = list(messages)
        self.keep_failed_run = transient
        self.run_user_message = None

    def run_stream(self, user_message):
        self.run_user_message = {"role": "user", "content": [{"type": "text", "text": user_message}]}
        self.messages.append(self.run_user_message)
        raise Exception("model call failed")


def _run(monkeypatch, transient):
    agent = Agent.__new__(Agent)
    agent.model = object()
    agent.tools = []
    agent.max_steps = 100
    agent.messages = [
        {"role": "user", "content": [{"type": "text", "text": "q0"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "a0"}]},
    ]
    agent.messages_lock = threading.Lock()
    agent.get_full_system_prompt = lambda skill_filter=None: "sys"
    monkeypatch.setattr(agent_mod, "AgentStreamExecutor",
                        lambda **kw: _FailingExecutor(transient=transient, **kw))
    stub_sleep(monkeypatch)
    with pytest.raises(Exception):
        agent.run_stream("write the daily report")
    return [m["content"][0]["text"] for m in agent.messages]


def test_the_query_of_a_run_the_model_never_answered_is_kept(monkeypatch):
    assert _run(monkeypatch, transient=True) == ["q0", "a0", "write the daily report"]


def test_the_query_of_a_rejected_run_is_dropped(monkeypatch):
    assert _run(monkeypatch, transient=False) == ["q0", "a0"]
