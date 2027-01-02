"""The week view: each slot a schedule names, with what became of it."""

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from croniter import croniter

from agent.task import store as st
from agent.tools.scheduler.calendar import (
    build_calendar, executions_from_board, executions_from_runs,
)
from agent.tools.scheduler.time_utils import occurrences_between, upcoming_occurrences

_TZ = ZoneInfo("Asia/Shanghai")


def _ts(*args):
    return datetime(*args, tzinfo=_TZ).timestamp()


# Monday 2026-11-23 .. Monday 2026-11-30, Shanghai midnights.
BOUNDS = [_ts(2026, 11, 23 + i) for i in range(8)]


def _schedule(sid="daily", expr="0 9 * * *", **extra):
    task = {
        "id": sid, "name": sid, "enabled": True, "agent_id": "main",
        "created_at": "2026-11-01T00:00:00",
        "schedule": {"type": "cron", "expression": expr, "timezone": "Asia/Shanghai"},
        "action": {"type": "agent_task", "channel_type": "web", "receiver": ""},
    }
    task.update(extra)
    return task


def _by_day(result):
    days = {}
    for it in result["items"]:
        days.setdefault(it["day"], []).append(it["status"])
    return days


def test_occurrences_between_lists_cron_slots_in_range():
    found = occurrences_between(_schedule(), BOUNDS[0], BOUNDS[-1])
    assert found == [_ts(2026, 11, 23 + i, 9) for i in range(7)]


@pytest.fixture
def finite_cron():
    expr = "0 9 25,26 11 * 0 2026"
    if not croniter.is_valid(expr):
        pytest.skip("This croniter version does not support a year field")
    return _schedule(expr=expr, next_run_at="2026-11-25T09:00:00+08:00")


def test_calendar_keeps_slots_through_the_last_cron_date(finite_cron):
    result = build_calendar([finite_cron], [], BOUNDS, _ts(2026, 11, 23, 12))
    assert _by_day(result) == {2: ["scheduled"], 3: ["scheduled"]}


def test_reminders_keep_the_last_cron_date_even_at_the_limit(finite_cron):
    until = datetime(2026, 11, 30, tzinfo=_TZ)
    final = _ts(2026, 11, 26, 9)
    assert upcoming_occurrences(finite_cron, until, 2) == [_ts(2026, 11, 25, 9), final]
    assert upcoming_occurrences(finite_cron, until, 50, now=datetime(2026, 11, 25, 12, tzinfo=_TZ)) == [final]
    assert upcoming_occurrences(finite_cron, until, 50, now=datetime(2026, 11, 27, tzinfo=_TZ)) == []


def test_occurrences_between_lists_a_one_time_run_in_range():
    task = _schedule(schedule={"type": "once", "run_at": "2026-11-25T10:30:00+08:00",
                               "timezone": "Asia/Shanghai"})
    assert occurrences_between(task, BOUNDS[0], BOUNDS[-1]) == [_ts(2026, 11, 25, 10, 30)]
    assert occurrences_between(task, BOUNDS[3], BOUNDS[-1]) == []


def test_slots_match_runs_and_the_rest_are_missed_or_scheduled():
    now = _ts(2026, 11, 26, 12)  # Thursday noon
    runs = [
        {"run_id": "r1", "task_id": "daily", "status": "done", "started_at": _ts(2026, 11, 23, 9, 0, 3),
         "ended_at": _ts(2026, 11, 23, 9, 1)},
        {"run_id": "r2", "task_id": "daily", "status": "error", "started_at": _ts(2026, 11, 24, 9, 0, 3)},
        {"run_id": "r4", "task_id": "daily", "status": "done", "started_at": _ts(2026, 11, 26, 9, 0, 1)},
    ]
    result = build_calendar([_schedule()], executions_from_runs(runs, set()), BOUNDS, now)
    assert _by_day(result) == {
        0: ["done"], 1: ["failed"], 2: ["missed"], 3: ["done"],
        4: ["scheduled"], 5: ["scheduled"], 6: ["scheduled"],
    }
    assert result["items"][0]["run"]["run_id"] == "r1"


def test_an_early_run_does_not_fill_yesterdays_missed_slot():
    runs = [{"task_id": "daily", "status": "done", "started_at": _ts(2026, 11, 24, 8, 59)}]
    result = build_calendar([_schedule()], executions_from_runs(runs, set()), BOUNDS[:3], _ts(2026, 11, 24, 12))
    assert _by_day(result) == {0: ["missed"], 1: ["done"]}


def test_a_slot_just_passed_is_still_scheduled():
    now = _ts(2026, 11, 23, 9, 5)
    result = build_calendar([_schedule()], [], BOUNDS[:2], now)
    assert _by_day(result) == {0: ["scheduled"]}


def test_a_slot_skipped_behind_a_running_board_task():
    now = _ts(2026, 11, 24, 12)
    board = [{"id": 7, "schedule_id": "daily", "status": "waiting", "title": "daily",
              "created_at": _ts(2026, 11, 23, 9, 0, 2), "finished_at": 0, "origin": {}}]
    result = build_calendar([_schedule()], executions_from_board(board), BOUNDS[:3], now)
    assert _by_day(result) == {0: ["waiting"], 1: ["skipped"]}
    assert result["items"][0]["board_task_id"] == 7
    assert result["items"][1]["blocked_by"] == 7


def test_a_board_task_stands_for_its_run_record():
    board = [{"id": 7, "schedule_id": "daily", "status": "done", "title": "daily",
              "created_at": _ts(2026, 11, 23, 9), "finished_at": _ts(2026, 11, 23, 9, 2), "origin": {}}]
    runs = [{"run_id": "r1", "task_id": "daily", "status": "done", "started_at": _ts(2026, 11, 23, 9, 2),
             "background_task_id": 7}]
    executions = executions_from_board(board) + executions_from_runs(runs, {7})
    result = build_calendar([_schedule()], executions, BOUNDS[:2], _ts(2026, 11, 24))
    assert [(it["status"], it["board_task_id"]) for it in result["items"]] == [("done", 7)]


def test_manual_runs_stand_alone_and_disabled_or_new_tasks_are_not_missed():
    now = _ts(2026, 11, 26, 12)
    runs = [{"run_id": "m1", "task_id": "daily", "status": "done", "trigger": "manual",
             "started_at": _ts(2026, 11, 23, 9, 0, 30)}]
    paused = _schedule(enabled=False)
    result = build_calendar([paused], executions_from_runs(runs, set()), BOUNDS, now)
    assert [(it["status"], it["trigger"]) for it in result["items"]] == [("done", "manual")]

    fresh = _schedule(created_at=datetime(2026, 11, 25, 12, tzinfo=_TZ).replace(tzinfo=None).isoformat())
    with patch("agent.tools.scheduler.calendar._created_ts", return_value=_ts(2026, 11, 25, 12)):
        result = build_calendar([fresh], [], BOUNDS, now)
    assert _by_day(result) == {3: ["missed"], 4: ["scheduled"], 5: ["scheduled"], 6: ["scheduled"]}


def test_a_manual_run_after_a_missed_slot_makes_up_for_it():
    now = _ts(2026, 11, 24, 12)
    runs = [
        {"run_id": "m1", "task_id": "daily", "status": "done", "trigger": "manual",
         "started_at": _ts(2026, 11, 23, 16)},
        {"run_id": "m2", "task_id": "daily", "status": "done", "trigger": "manual",
         "started_at": _ts(2026, 11, 24, 8)},
    ]
    result = build_calendar([_schedule()], executions_from_runs(runs, set()), BOUNDS[:3], now)
    made_up, early, missed = result["items"]
    assert (made_up["day"], made_up["status"], made_up["made_up_at"]) == (0, "done", _ts(2026, 11, 23, 16))
    # A manual run that came before the slot does not make up for it.
    assert (early["day"], early["trigger"], early.get("made_up_at")) == (1, "manual", None)
    assert (missed["day"], missed["status"]) == (1, "missed")


def test_a_deleted_schedule_keeps_its_runs():
    runs = [{"run_id": "r1", "task_id": "gone", "status": "done", "task_name": "Old job",
             "started_at": _ts(2026, 11, 23, 15)}]
    result = build_calendar([], executions_from_runs(runs, set()), BOUNDS, _ts(2026, 11, 26))
    assert [(it["day"], it["name"], it["status"]) for it in result["items"]] == [(0, "Old job", "done")]


def test_a_task_firing_many_times_a_day_is_summed_up():
    hourly = _schedule("hourly", "0 * * * *")
    now = _ts(2026, 11, 23, 12, 30)
    runs = [{"run_id": f"r{h}", "task_id": "hourly", "status": "done", "started_at": _ts(2026, 11, 23, h, 0, 5)}
            for h in range(0, 12)]
    result = build_calendar([hourly], executions_from_runs(runs, set()), BOUNDS[:2], now)
    assert result["items"] == []
    (summary,) = result["summaries"]
    assert summary["count"] == 24
    assert summary["counts"] == {"done": 12, "missed": 1, "scheduled": 11}


def test_every_minute_interval_covers_all_fourteen_calendar_days():
    bounds = [_ts(2026, 11, day) for day in range(10, 25)]
    task = _schedule("minute", schedule={"type": "interval", "seconds": 60, "timezone": "Asia/Shanghai"},
                     next_run_at=datetime.fromtimestamp(bounds[0], _TZ).isoformat())

    result = build_calendar([task], [], bounds, bounds[0])

    assert [(s["day"], s["count"]) for s in result["summaries"]] == [
        (day, 1440) for day in range(14)
    ]


def test_an_interval_shows_only_slots_ahead():
    task = _schedule("every2h", schedule={"type": "interval", "seconds": 7200},
                     next_run_at=datetime.fromtimestamp(_ts(2026, 11, 23, 14)).isoformat())
    now = _ts(2026, 11, 23, 13)
    result = build_calendar([task], [], BOUNDS[:2], now)
    assert [it["status"] for it in result["items"]] == ["scheduled"] * 5  # 14, 16, 18, 20, 22


def test_interval_run_stays_on_its_actual_day_near_the_next_slot():
    started = _ts(2026, 11, 23, 23, 59, 10)
    next_run = _ts(2026, 11, 24, 0, 1, 10)
    task = _schedule("every2m", schedule={"type": "interval", "seconds": 120},
                     next_run_at=datetime.fromtimestamp(next_run).isoformat())
    runs = [{"run_id": "r1", "task_id": "every2m", "status": "done", "started_at": started}]

    result = build_calendar([task], executions_from_runs(runs, set()), BOUNDS[:3], BOUNDS[1])

    (run,) = result["items"]
    assert (run["at"], run["day"], run["status"], run["run"]["run_id"]) == (
        started, 0, "done", "r1",
    )
    (upcoming,) = result["summaries"]
    assert upcoming["day"] == 1
    assert upcoming["first_at"] == next_run
    assert upcoming["counts"] == {"scheduled": 720}


def test_the_board_lists_schedule_runs_overlapping_a_range(tmp_path):
    board = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch("agent.task.store.time.time", return_value=1000.0):
        old = board.create_task("old", "p", source=st.SOURCE_SCHEDULE, schedule_id="a")
    with patch("agent.task.store.time.time", return_value=5000.0):
        inside = board.create_task("in", "p", source=st.SOURCE_SCHEDULE, schedule_id="a")
        board.create_task("chat", "p")
    board.update_task(old["id"], status=st.DONE, finished_at=1500.0)
    assert [t["id"] for t in board.list_schedule_runs(2000, 9000)] == [inside["id"]]
    board.update_task(old["id"], status=st.RUNNING, finished_at=0)
    assert [t["id"] for t in board.list_schedule_runs(2000, 9000)] == [old["id"], inside["id"]]


def test_existing_ids_leaves_out_deleted_tasks(tmp_path):
    board = st.TaskStore(str(tmp_path / "tasks.db"))
    kept = board.create_task("kept", "p", source=st.SOURCE_SCHEDULE)
    gone = board.create_task("gone", "p", source=st.SOURCE_SCHEDULE)
    board.delete_task(gone["id"])
    assert board.existing_ids([kept["id"], str(gone["id"]), "x", None]) == {kept["id"]}
    assert board.existing_ids([]) == set()


def test_runs_only_point_at_board_tasks_that_still_exist(tmp_path):
    from channel.web.api.scheduler import _mark_board_tasks

    board = st.TaskStore(str(tmp_path / "tasks.db"))
    kept = board.create_task("kept", "p", source=st.SOURCE_SCHEDULE)
    gone = board.create_task("gone", "p", source=st.SOURCE_SCHEDULE)
    board.delete_task(gone["id"])
    runs = [{"background_task_id": kept["id"]}, {"background_task_id": gone["id"]}, {"background_task_id": None}]
    with patch.object(st, "_store", board):
        _mark_board_tasks(runs)
    assert [r["background_task_exists"] for r in runs] == [True, False, False]


def _execution(sid, at, status="done"):
    return {
        "schedule_id": sid, "at": at, "status": status, "trigger": "manual",
        "name": sid, "agent_id": "main", "board_task_id": None, "until": None, "run": None,
    }


def test_a_schedule_that_is_not_a_mapping_still_renders_the_week():
    """One record whose stored `schedule` is a bare string must not take the
    whole week view down. `task.get("schedule") or {}` only stands in for an
    empty value, so the chained `.get("type")` raised AttributeError and the
    handler answered `{"status": "error"}` for every schedule. `time_utils`
    already reads the same field through `isinstance(..., dict)` -- see
    tests/test_scheduler_schedule_shape.py for the sibling read paths."""
    for bad in ("daily", 3.5, True, [1]):
        task = _schedule()
        task["schedule"] = bad
        assert build_calendar([task], [], BOUNDS, _ts(2026, 11, 23, 12)) == {
            "items": [], "summaries": [],
        }


def test_a_dense_day_summary_survives_a_schedule_that_is_not_a_mapping():
    """The summary row reads the interval from the same field."""
    task = _schedule()
    task["schedule"] = "daily"
    executions = [_execution("daily", _ts(2026, 11, 24, 8) + i * 60) for i in range(7)]
    result = build_calendar([task], executions, BOUNDS, _ts(2026, 11, 23, 12))
    assert [s["count"] for s in result["summaries"]] == [7]
    assert result["summaries"][0]["every_seconds"] is None


def test_invalid_schedule_keeps_its_history_and_other_tasks_slots():
    tasks = [_schedule("broken", expr="not a cron"), _schedule(),
             _schedule("bad_date", schedule={"type": "once", "run_at": "not a date"}),
             _schedule("bad_zone", schedule={"type": "cron", "expression": "0 9 * * *", "timezone": "No/Zone"}),
             _schedule("bad_expr", expr=5)]
    at = _ts(2026, 11, 23, 8)
    result = build_calendar(tasks, [_execution("broken", at)], BOUNDS[:2], _ts(2026, 11, 23, 12))

    assert [(item["schedule_id"], item["status"], item["at"]) for item in result["items"]] == [
        ("broken", "done", at), ("daily", "missed", _ts(2026, 11, 23, 9)),
    ]


def test_calendar_handler_matches_catchup_run_after_midnight_boundary(tmp_path):
    """A 23:59 cron slot whose catch-up starts at 00:02 past the requested end
    boundary (within CATCH_UP_SECONDS) must still be marked done (#4975)."""
    import json
    from types import SimpleNamespace
    from channel.web.api import scheduler as sched_api

    # 2026-11-29 00:00 .. 2026-11-30 00:00 Asia/Shanghai
    day_start = _ts(2026, 11, 29, 0, 0)
    day_end = _ts(2026, 11, 30, 0, 0)
    catchup_at = day_end + 120  # 00:02 next day (180s after 23:59 slot)
    now = day_end + 3600  # 01:00 next day

    schedule = _schedule("nightly", expr="59 23 * * *")
    board = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st.time, "time", return_value=catchup_at):
        task = board.create_task("nightly", "p", source=st.SOURCE_SCHEDULE, schedule_id="nightly")
    board.update_task(task["id"], status=st.DONE, finished_at=catchup_at + 10)

    fake_sched_store = SimpleNamespace(list_tasks=lambda: [dict(schedule)])
    fake_web = SimpleNamespace(
        header=lambda *a, **kw: None,
        input=lambda **kw: SimpleNamespace(bounds=f"{day_start},{day_end}"),
    )

    with patch.object(sched_api, "_require_auth", return_value=None), \
         patch.object(sched_api, "_global_task_store", return_value=fake_sched_store), \
         patch.object(sched_api, "web", fake_web), \
         patch.object(sched_api.time, "time", return_value=now), \
         patch.object(st, "_store", board), \
         patch("agent.memory.get_conversation_store", return_value=None):
        payload = json.loads(sched_api.SchedulerCalendarHandler().GET())

    assert payload["status"] == "success"
    statuses = [it["status"] for it in payload["items"] if it["schedule_id"] == "nightly"]
    assert statuses == ["done"]


def test_calendar_does_not_steal_next_day_slot_execution_past_boundary():
    """Loading executions past the end boundary for catch-up must not match
    a next-day slot's on-time run to an earlier missed slot."""
    day_start = _ts(2026, 11, 29, 0, 0)
    day_end = _ts(2026, 11, 30, 0, 0)
    now = day_end + 3600

    # Fires at 23:55 and 00:00 (every 5 min)
    schedule = _schedule("five_min", expr="0,55 0,23 * * *")
    # Only the 00:00 next-day slot ran; 23:55 was missed
    ex_midnight = {
        "schedule_id": "five_min", "at": day_end, "status": "done",
        "trigger": "scheduled", "name": "five_min", "agent_id": "main",
        "board_task_id": None, "until": day_end + 5, "run": None,
    }
    result = build_calendar([schedule], [ex_midnight], [day_start, day_end], now)
    slot_2355 = [it for it in result["items"] if it["at"] == _ts(2026, 11, 29, 23, 55)]
    assert len(slot_2355) == 1
    assert slot_2355[0]["status"] == "missed"
