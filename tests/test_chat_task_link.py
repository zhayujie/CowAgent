# encoding:utf-8
"""A scheduled reply in a chat links to the background task it ran as."""

from pathlib import Path
from unittest.mock import patch

from agent.memory.conversation_store import ConversationStore
from agent.task import store as st


def _chat(tmp_path):
    convs = ConversationStore(Path(tmp_path) / "index.db")
    for run_id, text, task_id in (("r-sched", "weekly plan", 7), ("r-gone", "old plan", 99)):
        convs.create_run(run_id, task_source="scheduler", task_id="sched-1", session_id="s1")
        convs.finish_run(run_id, status="done", extras={"background_task_id": task_id})
        convs.append_messages("s1", [
            {"role": "user", "content": [{"type": "text", "text": "[SCHEDULED] plan"}], "run_id": run_id},
            {"role": "assistant", "content": [{"type": "text", "text": text}], "run_id": run_id},
        ])
    convs.create_run("r-chat", session_id="s1")
    convs.append_messages("s1", [
        {"role": "user", "content": [{"type": "text", "text": "hello"}], "run_id": "r-chat"},
        {"role": "assistant", "content": [{"type": "text", "text": "hi"}], "run_id": "r-chat"},
    ])
    return convs


def _tasks(tmp_path):
    tasks = st.TaskStore(str(Path(tmp_path) / "tasks.db"))
    for _ in range(7):
        tasks.create_task("t", "p")
    return tasks


def test_history_turns_carry_their_run(tmp_path):
    convs = _chat(tmp_path)
    replies = [m for m in convs.load_history_page("s1")["messages"] if m["role"] == "assistant"]
    assert [m.get("run_id") for m in replies] == ["r-sched", "r-gone", "r-chat"]
    assert set(convs.get_runs(["r-sched", "r-chat", "missing"])) == {"r-sched", "r-chat"}


def test_only_a_scheduled_reply_whose_task_exists_gets_a_link(tmp_path):
    from channel.web.api.sessions import _link_board_tasks

    convs = _chat(tmp_path)
    tasks = _tasks(tmp_path)
    messages = convs.load_history_page("s1")["messages"]
    with patch.object(st, "_store", tasks), patch("agent.task.settings.is_enabled", return_value=True):
        _link_board_tasks(messages, convs)
    links = {m["content"]: m.get("task_id") for m in messages if m["role"] == "assistant"}
    assert links == {"weekly plan": 7, "old plan": None, "hi": None}


def test_no_links_while_background_tasks_are_off(tmp_path):
    from channel.web.api.sessions import _link_board_tasks

    convs = _chat(tmp_path)
    messages = convs.load_history_page("s1")["messages"]
    with patch("agent.task.settings.is_enabled", return_value=False), \
            patch.object(st, "get_task_store", side_effect=AssertionError("store opened")):
        _link_board_tasks(messages, convs)
    assert not any("task_id" in m for m in messages)


def _task_steps():
    def step(action, result, **extra):
        return {"type": "tool", "name": "task", "arguments": {"action": action},
                "result": result, **extra}
    return [{"role": "assistant", "steps": [
        step("create", "Background task #3 \"t\" is created; its result will be sent back."),
        step("create", "已创建后台任务 #99「gone」，完成后结果会发回这个对话。"),
        step("create", "Error: prompt is required for create", is_error=True),
        step("follow", "Task #3 picks this up."),
    ]}]


def test_a_task_started_in_chat_gets_its_link_back_in_history(tmp_path):
    from channel.web.api.sessions import _add_task_displays

    tasks = _tasks(tmp_path)
    messages = _task_steps()
    with patch.object(st, "_store", tasks), patch("agent.task.settings.is_enabled", return_value=True), \
            patch("common.i18n.t", side_effect=lambda zh, en: en):
        _add_task_displays(messages)
    displays = [s.get("display") for s in messages[0]["steps"]]
    assert displays == ["Running in the background: [#3 t](#task-3)", None, None, None]


def test_no_task_links_in_history_while_background_tasks_are_off():
    from channel.web.api.sessions import _add_task_displays

    messages = _task_steps()
    with patch("agent.task.settings.is_enabled", return_value=False), \
            patch.object(st, "get_task_store", side_effect=AssertionError("store opened")):
        _add_task_displays(messages)
    assert not any(s.get("display") for s in messages[0]["steps"])
