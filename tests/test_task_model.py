# encoding:utf-8
"""A task that names a model runs on it, and on its Agent's own model when
the named one cannot be used."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.task import model as task_model
from agent.task import runner
from agent.task import store as st

_CATALOG = [
    {"id": "deepseek", "label": {"zh": "DeepSeek", "en": "DeepSeek"}, "models": ["deepseek-flash"]},
    {"id": "claudeAPI", "label": {"zh": "Claude", "en": "Claude"}, "models": ["claude-sonnet-5"]},
]


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance), patch("agent.task.runner.wake_runner"):
        yield instance


@pytest.fixture
def catalog():
    with patch.object(task_model, "available_models", return_value=_CATALOG):
        yield


def test_the_task_keeps_the_model_it_was_created_with(store):
    task = runner.create_task("t", "p", model="claude-sonnet-5", provider="claudeAPI")
    again = store.get_task(task["id"])
    assert (again["model"], again["provider"]) == ("claude-sonnet-5", "claudeAPI")
    assert store.create_task("plain", "p")["model"] == ""


def test_only_a_model_that_can_be_used_resolves(catalog):
    assert task_model.resolve("Claude-Sonnet-5") == ("claudeAPI", "claude-sonnet-5")
    assert task_model.resolve("claude-sonnet-5", "claudeAPI") == ("claudeAPI", "claude-sonnet-5")
    assert task_model.resolve("claude-sonnet-5", "deepseek") is None
    assert task_model.resolve("gpt-9") is None
    assert task_model.resolve("") is None


def test_the_run_pins_a_usable_model_and_unpins_one_that_is_not(catalog):
    with patch("agent.workspace.session_prefs.set_prefs") as set_prefs:
        task_model.pin({"id": 1, "model": "claude-sonnet-5"}, "task_1", "dev")
        set_prefs.assert_called_once_with("task_1", "dev", provider="claudeAPI", model="claude-sonnet-5")

        set_prefs.reset_mock()
        task_model.pin({"id": 1, "model": "gpt-9"}, "task_1", "dev")
        set_prefs.assert_called_once_with("task_1", "dev", provider=None, model=None)

        set_prefs.reset_mock()
        task_model.pin({"id": 1, "model": ""}, "task_1", "dev")
        set_prefs.assert_not_called()


def test_split_off_tasks_keep_the_parent_model_unless_told_otherwise(store):
    parent = store.create_task("scan", "p", agent_id="dev", model="claude-sonnet-5", provider="claudeAPI")
    kept = runner.split_task(parent, "a", "p", dedupe_key="k1")
    assert (kept["model"], kept["provider"]) == ("claude-sonnet-5", "claudeAPI")
    changed = runner.split_task(parent, "b", "p", dedupe_key="k2", model="deepseek-flash")
    assert (changed["model"], changed["provider"]) == ("deepseek-flash", "")


def test_the_tool_says_when_the_model_cannot_be_used(store, catalog):
    from agent.tools.task.task import TaskTool

    parent = store.create_task("scan", "p", agent_id="dev")
    tool = TaskTool()
    tool.context = SimpleNamespace(_current_context={"is_task": True, "task_id": str(parent["id"])})
    ok = tool.execute({"action": "create", "title": "a", "prompt": "p", "key": "k1",
                       "model": "claude-sonnet-5"})
    assert "not available" not in ok.result
    bad = tool.execute({"action": "create", "title": "b", "prompt": "p", "key": "k2", "model": "gpt-9"})
    assert "not available" in bad.result and "claude-sonnet-5" in bad.result


def _llm_model(session_model=None):
    from bridge.agent_bridge import AgentLLMModel

    model = AgentLLMModel.__new__(AgentLLMModel)
    model._bot = None
    model.set_session_override("claudeAPI" if session_model else None, session_model)
    return model


def test_a_failing_pinned_model_gives_way_to_the_agent_own_once():
    model = _llm_model("claude-sonnet-5")
    assert model.drop_session_pin() is True
    assert model._session_model is None
    assert model.drop_session_pin() is False
    assert _llm_model(None).drop_session_pin() is False


def test_only_a_task_run_leaves_its_pinned_model_on_failure():
    from agent.protocol.agent_stream import AgentStreamExecutor

    calls = []

    class Fake:
        def drop_session_pin(self):
            calls.append("drop")
            return True

        def use_fallback(self):
            calls.append("chain")
            return False

    for is_task, expected in ((True, ["drop"]), (False, ["chain"])):
        calls.clear()
        executor = AgentStreamExecutor.__new__(AgentStreamExecutor)
        executor.model = Fake()
        executor.agent = SimpleNamespace(_current_context={"is_task": is_task})
        assert executor._switch_to_fallback("down") is (is_task is True)
        assert calls == expected
