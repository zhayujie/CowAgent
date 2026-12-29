# encoding:utf-8
"""The board needs no switch: its tools, routes and scheduled hand-off work
on any config. The board's own settings only shape chat creation and how many
tasks run at once."""

import json
from unittest.mock import patch

import pytest

from agent.task import settings
from agent.task import store as st


def test_defaults_and_values():
    for raw, chat, limit in (
        ({}, True, 5),
        ({"task": {"enabled": False}}, True, 5),
        ({"task": True}, True, 5),
        ({"task": {"chat_create": False, "max_concurrency": 3}}, False, 3),
        ({"task": {"chat_create": "false", "max_concurrency": 150}}, True, 99),
        ({"task": {"max_concurrency": "x"}}, True, 5),
        ({"task": {"max_concurrency": 0}}, True, 1),
    ):
        with patch("config.conf", return_value=raw):
            assert settings.task_settings()["chat_create"] is chat
            assert settings.chat_create_enabled() is chat
            assert settings.task_settings()["max_concurrency"] == limit


def test_task_tools_are_always_registered():
    from agent.tools import RequestApprovalTool, TaskTool
    from agent.tools.tool_manager import _available_here

    with patch("config.conf", return_value={"task": {"enabled": False, "chat_create": False}}):
        assert _available_here("task", TaskTool)
        assert _available_here("request_approval", RequestApprovalTool)


def test_scheduled_agent_task_goes_to_the_board_on_any_config(tmp_path):
    from agent.task.runner import handoff_scheduled_task

    board = st.TaskStore(str(tmp_path / "tasks.db"))
    schedule = {"id": "job1", "name": "daily", "action": {
        "type": "agent_task", "channel_type": "feishu", "receiver": "u1", "task_description": "report"}}
    with patch.object(st, "_store", board), patch("agent.task.runner.wake_runner"), \
            patch("config.conf", return_value={"task": {"enabled": False, "chat_create": False}}):
        assert handoff_scheduled_task(schedule, "a1") is True
    [task] = board.list_tasks()
    assert task["source"] == st.SOURCE_SCHEDULE and task["schedule_id"] == "job1"


def test_scheduled_task_stays_on_board_when_wake_fails(tmp_path):
    from agent.tools.scheduler import integration

    board = st.TaskStore(str(tmp_path / "tasks.db"))
    schedule = {"id": "job1", "action": {"type": "agent_task", "task_description": "report"}}
    with patch.object(st, "_store", board), patch.object(integration, "_is_channel_ready", return_value=True), \
            patch("agent.task.runner.wake_runner", side_effect=RuntimeError("runner unavailable")) as wake, \
            patch.object(integration, "_record_scheduler_run", return_value=None) as record, \
            patch.object(integration, "_execute_agent_task", return_value=True) as inline:
        assert integration._run_scheduled_task(schedule, object(), "a1") is True

    wake.assert_called_once_with()
    [task] = board.claim_next(2, scheduled=True)
    assert task["schedule_id"] == "job1"
    inline.assert_not_called()
    record.assert_not_called()


@pytest.mark.parametrize("failure", ["create_task", "_task_row"])
def test_scheduled_task_falls_back_inline_when_enqueue_fails(tmp_path, failure):
    from agent.tools.scheduler import integration

    board = st.TaskStore(str(tmp_path / "tasks.db"))
    schedule = {"id": "job1", "action": {"type": "agent_task", "task_description": "report"}}
    # Fail before insertion or while building the result from the inserted row.
    with patch.object(st, "_store", board), patch.object(integration, "_is_channel_ready", return_value=True), \
            patch.object(board, failure, side_effect=OSError("board unavailable")) as failed, \
            patch("agent.task.runner.wake_runner") as wake, \
            patch.object(integration, "_record_scheduler_run", return_value=None), \
            patch.object(integration, "_execute_agent_task", return_value=True) as inline:
        assert integration._run_scheduled_task(schedule, object(), "a1") is True

    failed.assert_called_once()
    wake.assert_not_called()
    inline.assert_called_once()
    assert board.list_tasks() == []


def test_config_says_the_board_is_there():
    from channel.web.api import config as api

    raw = {"task": {"enabled": False}}
    with patch("config.conf", return_value=raw), patch.object(api, "conf", return_value=raw), \
            patch.object(api, "_require_auth"), patch.object(api.web, "header"):
        shown = json.loads(api.ConfigHandler().GET())
    assert shown["task_enabled"] is True


def test_the_general_config_save_never_writes_task_settings():
    from channel.web.api import config as api

    saved = {}
    updates = {"enable_thinking": True, "task_enabled": True, "task_chat_create": False}
    with patch("config.conf", return_value={}), \
            patch.object(api, "conf", return_value={}), \
            patch.object(api, "_require_auth"), \
            patch.object(api.web, "header"), \
            patch.object(api.web, "data", return_value=json.dumps({"updates": updates}).encode()), \
            patch.object(api, "_read_config_file_for_write", return_value={}), \
            patch.object(api, "_write_config_file_for_write", side_effect=lambda path, cfg: saved.update(cfg)), \
            patch.object(api, "_is_password_enabled", return_value=False):
        api.ConfigHandler()._save_settings()
    assert saved == {"enable_thinking": True}


class _Saved:
    def __init__(self, file_cfg):
        self.file = file_cfg
        self.live = {}

    def __enter__(self):
        import channel.web.core._common as common

        self._patches = [
            patch.object(common, "_read_config_file_for_write", side_effect=lambda: json.loads(json.dumps(self.file))),
            patch.object(common, "_write_config_file_for_write", side_effect=self._write),
            patch("config.conf", return_value=self.live),
        ]
        for p in self._patches:
            p.start()
        return self

    def _write(self, path, cfg):
        self.file = cfg

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


def test_saving_keeps_the_rest_of_the_section():
    with _Saved({"model": "m", "task": {"notify_webhook": "https://hook", "enabled": True}}) as s:
        result = settings.save_task_settings({"chat_create": False, "max_concurrency": 420, "other": 1})
    assert s.file["model"] == "m"
    assert s.file["task"] == {"notify_webhook": "https://hook", "enabled": True,
                              "chat_create": False, "max_concurrency": 99}
    assert s.live["task"] == s.file["task"]
    assert result["chat_create"] is False and result["max_concurrency"] == 99


def test_a_failed_write_changes_nothing_live():
    import channel.web.core._common as common

    live = {"task": {"max_concurrency": 2}}
    with patch.object(common, "_read_config_file_for_write", return_value={}), \
            patch.object(common, "_write_config_file_for_write", side_effect=OSError("disk full")), \
            patch("config.conf", return_value=live):
        with pytest.raises(OSError):
            settings.save_task_settings({"max_concurrency": 4})
    assert live == {"task": {"max_concurrency": 2}}


@pytest.mark.parametrize("body,error", [
    ({}, "nothing to update"),
    ({"chat_create": "no"}, "chat_create must be true or false"),
    ({"max_concurrency": "3"}, "max_concurrency must be an integer"),
    ({"max_concurrency": True}, "max_concurrency must be an integer"),
])
def test_settings_endpoint_rejects_bad_input(body, error):
    from channel.web.api import tasks as api

    with patch.object(api, "_require_auth"), patch.object(api.web, "header"), \
            patch.object(api.web, "data", return_value=json.dumps(body).encode()), \
            patch("agent.task.settings.save_task_settings", side_effect=AssertionError("saved")):
        result = json.loads(api.TaskSettingsHandler().POST())
    assert result == {"status": "error", "message": error}


def test_settings_endpoint_saves_and_wakes_the_runner():
    from channel.web.api import tasks as api

    body = {"chat_create": False, "max_concurrency": 3}
    with patch.object(api, "_require_auth"), patch.object(api.web, "header"), \
            patch.object(api.web, "data", return_value=json.dumps(body).encode()), \
            patch("agent.task.settings.save_task_settings", return_value={"chat_create": False}) as save, \
            patch("agent.task.runner.wake_runner") as wake:
        result = json.loads(api.TaskSettingsHandler().POST())
    save.assert_called_once_with(body)
    wake.assert_called_once()
    assert result == {"status": "success", "settings": {"chat_create": False}}
