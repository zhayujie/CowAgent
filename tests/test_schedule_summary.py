"""A scheduled task's rule and next run as the IM task list words them."""

import pytest

from agent.tools.scheduler.summary import next_run_text, schedule_text


@pytest.fixture
def zh(monkeypatch):
    monkeypatch.setattr("common.i18n.t", lambda zh, en: zh)


@pytest.fixture
def en(monkeypatch):
    monkeypatch.setattr("common.i18n.t", lambda zh, en: en)


def test_rules_in_chinese(zh):
    assert schedule_text({"type": "cron", "expression": "0 9 * * *"}) == "cron 0 9 * * *"
    assert schedule_text({"type": "interval", "seconds": 5400}) == "每 1 小时 30 分钟"
    assert schedule_text({"type": "once", "run_at": "2026-12-14T09:00:00"}) == "一次性 2026-12-14 09:00"
    assert schedule_text(None) == "未知规则"


def test_rules_in_english(en):
    assert schedule_text({"type": "interval", "seconds": 90}) == "every 1m 30s"
    assert schedule_text({"type": "once"}) == "once"


def test_next_run_drops_seconds_and_survives_bad_values(en):
    assert next_run_text({"next_run_at": "2026-09-09T09:00:00"}) == "2026-09-09 09:00"
    assert next_run_text({"next_run_at": "not a time"}) == "not a time"
    assert next_run_text({}) == "-"


def test_im_task_list_puts_each_task_on_one_line(zh, monkeypatch):
    import os

    import plugins

    monkeypatch.setattr(plugins.instance, "current_plugin_path", os.path.join(os.getcwd(), "plugins", "cow_cli"))
    from plugins.cow_cli import cow_cli
    from plugins.cow_cli.cow_cli import CowCliPlugin

    monkeypatch.setattr(cow_cli, "_t", lambda zh, en: zh)

    text = CowCliPlugin._format_tasks([
        {"id": "bfa36ddf", "name": "日报推送", "enabled": False,
         "schedule": {"type": "cron", "expression": "0 9 * * *"}, "next_run_at": "2026-09-09T09:00:00"},
        {"id": "ab12cd34", "name": "喝水", "enabled": True,
         "schedule": {"type": "interval", "seconds": 3600}, "next_run_at": "2026-12-13T17:00:00"},
    ])

    assert text.splitlines()[2:] == [
        "1. ⏸️ 日报推送 · cron 0 9 * * * · 已暂停 · ID bfa36ddf",
        "2. ✅ 喝水 · 每 1 小时 · 下次 2026-12-13 17:00 · ID ab12cd34",
    ]
