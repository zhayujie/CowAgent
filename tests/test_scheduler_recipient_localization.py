from types import SimpleNamespace

import pytest

from agent.tools.scheduler.scheduler_tool import SchedulerTool
from bridge.context import Context
from common import i18n


@pytest.mark.parametrize(
    ("language", "user", "group", "unknown"),
    [
        ("en", "User", "Group chat", "Unknown"),
        ("zh", "用户", "群聊", "未知"),
    ],
)
def test_receiver_name_fallbacks_follow_locale(monkeypatch, language, user, group, unknown):
    monkeypatch.setattr(i18n, "_resolved_lang", language)
    tool = SchedulerTool({"channel_type": "web"})
    context = Context()
    assert tool._get_receiver_name(context) == unknown

    context["msg"] = SimpleNamespace(from_user_nickname="", other_user_nickname="")
    context["isgroup"] = False
    assert tool._get_receiver_name(context) == user
    context["isgroup"] = True
    assert tool._get_receiver_name(context) == group

    context["msg"].from_user_nickname = "小林"
    context["msg"].other_user_nickname = "旅行计划"
    assert tool._get_receiver_name(context) == "旅行计划"
    context["isgroup"] = False
    assert tool._get_receiver_name(context) == "小林"
