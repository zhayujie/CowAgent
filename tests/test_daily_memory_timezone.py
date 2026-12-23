"""Tests for the global ``timezone`` setting across memory, prompts, time tool, and scheduler."""

import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.memory.manager import MemoryManager
from agent.memory.summarizer import MemoryFlushManager, ensure_daily_memory_file
from agent.prompt.builder import build_agent_system_prompt
from agent.task import overview
from agent.tools.current_time.current_time import current_time_info
from agent.tools.scheduler.scheduler_service import SchedulerService
from agent.tools.scheduler.scheduler_tool import SchedulerTool
from bridge.agent_initializer import AgentInitializer
from common import timezone as tz_utils
from config import conf


UTC = timezone.utc


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).replace(tzinfo=UTC)


def _freeze_utc(monkeypatch, instant: datetime):
    """Pin common.timezone.datetime.now() to a fixed UTC instant."""
    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return instant.astimezone().replace(tzinfo=None)
            return instant.astimezone(tz)

    monkeypatch.setattr(tz_utils, "datetime", _FrozenDateTime)


@pytest.fixture(autouse=True)
def _reset_timezone(monkeypatch):
    monkeypatch.delitem(conf(), "timezone", raising=False)


def test_configured_timezone_drives_daily_memory_prompt_and_time_tool(tmp_path, monkeypatch):
    # 2026-12-08 02:25Z is 2026-12-07 18:25 in America/Los_Angeles and 2026-12-08 10:25 in Asia/Shanghai.
    _freeze_utc(monkeypatch, _utc("2026-12-08T02:25:00"))
    monkeypatch.setitem(conf(), "timezone", "America/Los_Angeles")

    mgr = MemoryFlushManager(tmp_path)
    assert mgr.get_today_memory_file().name == "2026-12-07.md"
    assert ensure_daily_memory_file(tmp_path).name == "2026-12-07.md"
    assert mgr.write_daily_summary("- discussed release", reason="trim") is True
    assert "## Trimmed Context (18:25)" in (tmp_path / "memory" / "2026-12-07.md").read_text(encoding="utf-8")

    # Deep Dream reads the configured zone's today file and writes its diary under the same date.
    class _StubModel:
        def call(self, request):
            return {"choices": [{"message": {"content": "[MEMORY]\n- fact\n\n[DREAM]\nnotes\n"}}]}

    mgr.llm_model = _StubModel()
    assert mgr.deep_dream(lookback_days=1) is True
    assert (tmp_path / "memory" / "dreams" / "2026-12-07.md").exists()

    # Prompt memory section, runtime section, and time tool all agree on 2026-12-07 / UTC-08.
    time_info = current_time_info()
    assert time_info["date"] == "2026-12-07"
    assert time_info["time"] == "18:25:00"
    assert time_info["timezone"] == "UTC-08"

    prompt = build_agent_system_prompt(
        workspace_dir=str(tmp_path),
        language="en",
        tools=[SimpleNamespace(name="memory_search"), SimpleNamespace(name="memory_get")],
        memory_manager=object(),
        runtime_info={"_get_current_time": current_time_info},
    )
    assert "memory/2026-12-07.md" in prompt
    assert "2026-12-07" in prompt
    assert "(UTC-08)" in prompt
    assert "memory/2026-12-08.md" not in prompt

    # Temporal decay treats 2026-12-07 as today (evergreen = 1.0) even though UTC is already Dec 8.
    assert MemoryManager._compute_temporal_decay("memory/2026-12-07.md") == 1.0

    # Switching configured zone to Asia/Shanghai moves today to 2026-12-08 (and decays Dec 7).
    monkeypatch.setitem(conf(), "timezone", "Asia/Shanghai")
    assert mgr.get_today_memory_file().name == "2026-12-08.md"
    assert current_time_info()["date"] == "2026-12-08"
    assert MemoryManager._compute_temporal_decay("memory/2026-12-07.md") < 1.0


def test_empty_timezone_matches_server_local_time(monkeypatch):
    instant = _utc("2026-12-08T02:25:00")
    _freeze_utc(monkeypatch, instant)
    monkeypatch.setitem(conf(), "timezone", "")

    assert tz_utils.now_in_timezone() == instant.astimezone()
    assert SchedulerTool()._parse_schedule("once", "2026-12-08T19:00:00") == {
        "type": "once",
        "run_at": "2026-12-08T19:00:00",
    }


def test_invalid_timezone_logs_warning_and_falls_back(monkeypatch, caplog):
    instant = _utc("2026-12-08T02:25:00")
    _freeze_utc(monkeypatch, instant)
    monkeypatch.setitem(conf(), "timezone", "Invalid/Zone")
    # common.log.logger disables propagation by default; enable it so caplog captures warnings.
    monkeypatch.setattr(tz_utils.logger, "propagate", True)
    monkeypatch.setattr(tz_utils, "_warned_invalid", set())

    with caplog.at_level("WARNING", logger=tz_utils.logger.name):
        result = tz_utils.now_in_timezone()
        logged = len(caplog.records)
        tz_utils.now_in_timezone()

    assert result == instant.astimezone()
    assert "Invalid/Zone" in caplog.text
    # The setting is read on every scheduler tick; a bad value is logged once.
    assert len(caplog.records) == logged
    # An invalid global timezone must not be persisted onto newly parsed schedules.
    assert "timezone" not in SchedulerTool()._parse_schedule("once", "2026-12-08T19:00:00")


def test_scheduler_and_daily_flush_follow_configured_timezone(monkeypatch):
    monkeypatch.setitem(conf(), "timezone", "America/Los_Angeles")
    tool = SchedulerTool()
    service = SchedulerService.__new__(SchedulerService)

    # A 19:00 reminder scheduled without an explicit timezone fires at 19:00 LA (03:00Z next day).
    once_schedule = tool._parse_schedule("once", "2026-12-07T19:00:00")
    assert once_schedule == {
        "type": "once",
        "run_at": "2026-12-08T03:00:00+00:00",
        "timezone": "America/Los_Angeles",
    }

    cron_schedule = tool._parse_schedule("cron", "0 19 * * *")
    assert cron_schedule == {
        "type": "cron",
        "expression": "0 19 * * *",
        "timezone": "America/Los_Angeles",
    }

    rel_schedule = tool._parse_schedule("once", "+10m")
    assert rel_schedule["timezone"] == "America/Los_Angeles"
    assert rel_schedule["run_at"].endswith("+00:00")

    # Stored task with no schedule.timezone also inherits the configured timezone.
    implicit_task = {"id": "t1", "schedule": {"type": "cron", "expression": "0 19 * * *"}}
    next_run = service._calculate_next_run(implicit_task, _utc("2026-12-08T02:25:00"))
    assert next_run == _utc("2026-12-08T03:00:00")

    # An explicit schedule.timezone still overrides the global default.
    explicit_task = {
        "id": "t2",
        "schedule": {"type": "cron", "expression": "0 19 * * *", "timezone": "Asia/Shanghai"},
    }
    assert service._calculate_next_run(explicit_task, _utc("2026-12-08T02:25:00")) == _utc(
        "2026-12-08T11:00:00"
    )

    # Nightly 23:50 flush targets 23:52 in the configured zone and sleeps real UTC seconds across DST.
    _freeze_utc(monkeypatch, _utc("2026-12-08T02:25:00"))  # 18:25 LA
    target, wait_seconds = AgentInitializer._next_daily_flush_target(
        tz_utils.now_in_timezone(), last_run_date=None, jitter_min=52, jitter_sec=0
    )
    assert target.strftime("%Y-%m-%d %H:%M") == "2026-12-07 23:52"
    assert wait_seconds == pytest.approx(5 * 3600 + 27 * 60)

    # Spring-forward night in Australia/Melbourne (2026-10-03 23:55+10 -> 2026-10-04 23:55+11 = 23h).
    mel_now = datetime(2026, 10, 3, 23, 55, 0, tzinfo=ZoneInfo("Australia/Melbourne"))
    _, dst_wait = AgentInitializer._next_daily_flush_target(
        mel_now, last_run_date=mel_now.date(), jitter_min=55, jitter_sec=0
    )
    assert dst_wait == pytest.approx(23 * 3600)


def test_background_task_times_follow_configured_timezone(monkeypatch):
    monkeypatch.setitem(conf(), "timezone", "America/Los_Angeles")
    monkeypatch.setattr(overview.st, "get_task_store", lambda: SimpleNamespace(list_approvals=lambda **kw: []))

    detail = overview.task_detail({
        "id": 1, "status": "done",
        "created_at": _utc("2026-12-08T02:25:00").timestamp(),
        "finished_at": _utc("2026-12-08T02:40:00").timestamp(),
    })

    assert "2026-12-07 18:25" in detail
    assert "2026-12-07 18:40" in detail


def test_schedule_creation_time_follows_configured_timezone(monkeypatch):
    monkeypatch.setitem(conf(), "timezone", "America/Los_Angeles")
    created = _utc("2026-12-08T02:25:00")
    task = {
        "id": "t1", "name": "standup", "schedule": {"type": "cron", "expression": "0 19 * * *"},
        "next_run_at": "2026-12-08T03:00:00+00:00",
        # The store keeps the server's wall clock.
        "created_at": created.astimezone().replace(tzinfo=None).isoformat(),
    }
    tool = SchedulerTool()
    monkeypatch.setattr(tool, "_owned_task", lambda task_id: (task, None))

    details = tool._get_task(task_id="t1")

    assert "2026-12-07 19:00:00" in details  # next run
    assert "2026-12-07 18:25:00" in details  # created
