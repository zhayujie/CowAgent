# encoding:utf-8
"""With ``task.enabled`` off the instance behaves as if background tasks were
never added: no tools, no routes, no settings, no database."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.task import settings
from agent.task import store as st

_ON = {"task": {"enabled": True}}
_HIDDEN = {"task": {"enabled": False}}


class _NotFound(Exception):
    pass


@pytest.fixture
def no_store():
    def refuse():
        raise AssertionError("the task database must not be opened")

    with patch.object(st, "get_task_store", side_effect=refuse):
        yield


def test_feature_is_off_unless_set_to_true():
    for raw, on in (({}, False), (_HIDDEN, False), ({"task": {"enabled": "true"}}, False),
                    ({"task": True}, False), (_ON, True)):
        with patch("config.conf", return_value=raw):
            assert settings.is_enabled() is on
            assert settings.task_settings()["enabled"] is on


def test_task_tools_are_not_registered_without_the_feature():
    from agent.tools import RequestApprovalTool, SchedulerTool, TaskTool
    from agent.tools.tool_manager import _available_here

    with patch("config.conf", return_value=_HIDDEN):
        assert not _available_here("task", TaskTool)
        assert not _available_here("request_approval", RequestApprovalTool)
        assert _available_here("scheduler", SchedulerTool)
    with patch("config.conf", return_value=_ON):
        assert _available_here("task", TaskTool)
        assert _available_here("request_approval", RequestApprovalTool)


@pytest.mark.parametrize("handler,method,args", [
    ("TasksHandler", "GET", ()),
    ("TasksHandler", "POST", ()),
    ("TaskTargetsHandler", "GET", ()),
    ("TaskModelsHandler", "GET", ()),
    ("TaskSettingsHandler", "GET", ()),
    ("TaskSummaryHandler", "GET", ()),
    ("TaskInboxHandler", "GET", ()),
    ("TaskInboxHandler", "POST", ()),
    ("TaskDetailHandler", "GET", ("1",)),
    ("TaskActionHandler", "POST", ("1", "cancel")),
    ("ApprovalsHandler", "GET", ()),
    ("ApprovalDecideHandler", "POST", ("1",)),
    ("TaskPageHandler", "GET", ()),
])
def test_routes_are_absent_without_the_feature(no_store, handler, method, args):
    from channel.web.api import tasks as api

    with patch("config.conf", return_value=_HIDDEN), \
            patch.object(api.web, "notfound", return_value=_NotFound()), \
            patch.object(api, "_require_auth", side_effect=AssertionError("checked before auth")):
        with pytest.raises(_NotFound):
            getattr(getattr(api, handler)(), method)(*args)


@pytest.mark.parametrize("raw", [_HIDDEN, _ON])
def test_the_console_never_writes_task_settings(raw):
    from channel.web.api import config as api

    saved = {}
    updates = {"enable_thinking": True, "task_enabled": True, "task_chat_create": False}
    with patch("config.conf", return_value=dict(raw)), \
            patch.object(api, "conf", return_value=dict(raw)), \
            patch.object(api, "_require_auth"), \
            patch.object(api.web, "header"), \
            patch.object(api.web, "data", return_value=json.dumps({"updates": updates}).encode()), \
            patch.object(api, "_read_config_file_for_write", return_value={}), \
            patch.object(api, "_write_config_file_for_write", side_effect=lambda path, cfg: saved.update(cfg)), \
            patch.object(api, "_is_password_enabled", return_value=False):
        api.ConfigHandler()._save_settings()
    assert saved == {"enable_thinking": True}


def test_chat_replies_skip_the_store(no_store):
    from channel.chat_channel import ChatChannel

    context = {"channel_type": "web", "receiver": "u"}
    with patch("config.conf", return_value=_HIDDEN):
        channel = ChatChannel.__new__(ChatChannel)
        assert channel._handle_approval_reply(SimpleNamespace(content="通过 1", get=context.get)) is False


def test_config_only_says_whether_tasks_are_on():
    from channel.web.api import config as api

    def shown(raw):
        with patch("config.conf", return_value=raw), patch.object(api, "conf", return_value=raw), \
                patch.object(api, "_require_auth"), patch.object(api.web, "header"):
            return json.loads(api.ConfigHandler().GET())

    assert "task_enabled" not in shown(dict(_HIDDEN))
    on = shown(dict(_ON))
    assert on["task_enabled"] is True and "task_chat_create" not in on
