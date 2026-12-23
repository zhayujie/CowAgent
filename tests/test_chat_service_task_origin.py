"""Background tasks started through ChatService (the chat API, the cloud console)
belong to the conversation that asked for them."""
import threading
from types import SimpleNamespace

import pytest

from agent.chat.service import ChatService
from agent.task import runner
from agent.task import store as st
from agent.tools.task.task import TaskTool


@pytest.fixture
def chat(tmp_path, monkeypatch):
    """Run turns through ChatService; each calls the task tool with the given arguments."""
    store = st.TaskStore(str(tmp_path / "tasks.db"))
    monkeypatch.setattr(st, "get_task_store", lambda: store)
    monkeypatch.setattr(runner, "wake_runner", lambda: None)
    monkeypatch.setattr("agent.task.settings.chat_create_enabled", lambda: True)
    remembered = []
    monkeypatch.setattr(runner, "_get_bridge", lambda: SimpleNamespace(
        remember_task_output=lambda session_id, *a, **k: remembered.append(session_id)))
    pushed = []
    monkeypatch.setattr("agent.task.origin.send_text_to_origin", lambda origin, text: pushed.append(origin["channel_type"]))

    calls, results, agents = [], [], {}

    class Executor:
        def __init__(self, *, agent, messages, **kwargs):
            self.agent, self.messages = agent, list(messages)

        def run_stream(self, query):
            for args in calls:
                results.append(self.agent.tools[0].execute(args))

        def run_start_index(self):
            return None

    monkeypatch.setattr("agent.protocol.agent_stream.AgentStreamExecutor", Executor)

    def get_agent(session_id=None, agent_id=None):
        if session_id not in agents:
            tool = TaskTool()
            agents[session_id] = tool.context = SimpleNamespace(
                model=SimpleNamespace(), tools=[tool], max_steps=4, messages=[],
                messages_lock=threading.RLock(), workspace_dir=str(tmp_path),
                get_full_system_prompt=lambda: "system", _execute_post_process_tools=lambda: None,
            )
        return agents[session_id]

    service = ChatService(SimpleNamespace(
        agent_registry=SimpleNamespace(default_agent_id="primary"),
        _resolve_agent_id=lambda agent_id=None: agent_id or "primary",
        _cancel_key=lambda agent_id, key, default: key,
        get_agent=get_agent,
    ))
    monkeypatch.setattr(service, "_engine_peer", lambda agent_id: None)
    monkeypatch.setattr(service, "_persist_messages", lambda *a, **k: True)

    def turn(session_id, *tool_calls, channel_type="openai_api", **kwargs):
        calls[:], results[:] = tool_calls, []
        service.run("hi", session_id, lambda chunk: None, channel_type=channel_type, **kwargs)
        return list(results)

    return SimpleNamespace(turn=turn, store=store, remembered=remembered, pushed=pushed)


CREATE = {"action": "create", "title": "Report", "prompt": "Write the report"}
GET = {"action": "get", "task_id": 1}


@pytest.mark.parametrize("channel_type, by_admin", [("openai_api", False), ("web", True)])
def test_task_belongs_to_the_conversation_that_started_it(chat, channel_type, by_admin):
    chat.turn("mine", CREATE, channel_type=channel_type)
    origin = chat.store.get_task(1)["origin"]
    assert (origin["channel_type"], origin["session_id"], origin["by_admin"]) == (channel_type, "mine", by_admin)

    assert chat.turn("mine", GET)[0].status == "success"
    assert chat.turn("other", GET)[0].status == "error"

    runner.deliver_result({**chat.store.get_task(1), "result": "All done"})
    assert chat.remembered == ["mine"]
    # The API caller reads it with the next request; the console gets it pushed.
    assert chat.pushed == ([] if channel_type == "openai_api" else [channel_type])


def test_one_off_request_keeps_no_conversation_for_the_result(chat):
    created, found = chat.turn("request-1", CREATE, GET, persist=False)
    assert created.status == found.status == "success"

    runner.deliver_result({**chat.store.get_task(1), "result": "All done"})
    assert chat.remembered == []
