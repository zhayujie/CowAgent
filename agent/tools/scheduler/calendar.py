"""Scheduled tasks laid out over a span of days.

Each slot a schedule named in the span is matched with what actually ran: a
background task on the board, or a record in the run history. A slot already
past with nothing to show for it was skipped, because the schedule's previous
run was still going, or missed, because the service was not running then; a
manual run made after it, before the next slot, makes up for it.
Runs that match no slot (a manual "run now", an interval schedule's runs, a
deleted schedule's runs) are listed on their own. A task that fires many times
a day is summed up per day instead of listed slot by slot.
"""
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional

from agent.tools.scheduler.time_utils import occurrences_between, upcoming_occurrences
from common.log import logger

# More slots than this for one task on one day are shown as a summary.
DENSE_PER_DAY = 6
# The calendar API accepts 14 days. Allow a minute per slot even on a 25-hour day.
MAX_SLOTS = 14 * 25 * 60
# The scheduler still fires an occurrence this late (see SchedulerService._is_task_due).
CATCH_UP_SECONDS = 600
# A run may start a little before its slot when clocks drift.
EARLY_SECONDS = 120

_BOARD_STATUS = {
    "queued": "running", "running": "running", "waiting": "waiting",
    "done": "done", "failed": "failed", "cancelled": "cancelled",
}
_RUN_STATUS = {"done": "done", "error": "failed", "running": "running"}


def _spec(task: dict) -> dict:
    """The stored ``schedule`` spec, or an empty one when the store holds something else.

    ``task.get("schedule") or {}`` only stands in for an empty value: a bare
    string, a number or a list stays as it is and the chained ``.get`` then
    raises AttributeError. ``time_utils`` already guards the same field, so a
    task whose spec is not a mapping reads as legacy mode everywhere else.
    """
    spec = task.get("schedule") if isinstance(task, dict) else None
    return spec if isinstance(spec, dict) else {}


def _created_ts(schedule: dict) -> float:
    try:
        return datetime.fromisoformat(str(schedule.get("created_at") or "")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def executions_from_board(tasks: List[dict]) -> List[dict]:
    """Background tasks the scheduler started, as executions."""
    found = []
    for task in tasks or []:
        if not task.get("schedule_id"):
            continue
        origin = task.get("origin") or {}
        found.append({
            "schedule_id": str(task["schedule_id"]),
            "at": float(task.get("created_at") or 0),
            "status": _BOARD_STATUS.get(task.get("status"), "running"),
            "trigger": origin.get("trigger") or "scheduled",
            "name": task.get("title") or "",
            "agent_id": task.get("agent_id") or "",
            "board_task_id": task.get("id"),
            # None while the task is still going.
            "until": float(task["finished_at"]) if task.get("finished_at") else None,
            "run": None,
        })
    return found


def executions_from_runs(runs: List[dict], board_task_ids) -> List[dict]:
    """Run history records, as executions. A record of a background task that
    is still on the board is left out: the board task stands for it."""
    found = []
    for run in runs or []:
        status = _RUN_STATUS.get(run.get("status"))
        if not status or not run.get("task_id"):
            continue
        board_id = run.get("background_task_id")
        if board_id is not None and board_id in board_task_ids:
            continue
        found.append({
            "schedule_id": str(run["task_id"]),
            "at": float(run.get("started_at") or 0),
            "status": status,
            "trigger": run.get("trigger") or "scheduled",
            "name": run.get("task_name") or "",
            "agent_id": run.get("agent_id") or "",
            "board_task_id": None,
            "until": float(run["ended_at"]) if run.get("ended_at") else None,
            "run": run,
        })
    return found


def _slots(schedule: dict, start: float, end: float, now: float) -> List[float]:
    kind = _spec(schedule).get("type")
    if kind == "interval":
        # Only ahead: an interval's past runs are listed as they happened.
        if not schedule.get("enabled", True) or end <= now:
            return []
        frm = max(start, now)
        ahead = upcoming_occurrences(
            schedule, datetime.fromtimestamp(end), MAX_SLOTS, now=datetime.fromtimestamp(frm)
        )
        return [t for t in ahead if frm <= t < end]
    return occurrences_between(schedule, start, end, limit=MAX_SLOTS)


def _blocker(on_board: List[dict], at: float) -> Optional[dict]:
    """The board task of this schedule still going at ``at``, if any."""
    for ex in on_board:
        if ex["at"] > at:
            break
        if ex["until"] is None or ex["until"] > at:
            return ex
    return None



def execution_query_bounds(start: float, end: float) -> tuple[float, float]:
    """Query window for executions that can match slots in ``[start, end)``.

    Extends ``start`` back by ``EARLY_SECONDS`` and ``end`` forward by
    ``CATCH_UP_SECONDS`` so a slot near a boundary (e.g. a 23:59 cron slot
    whose catch-up starts at 00:02) still finds its execution.
    """
    return start - EARLY_SECONDS, end + CATCH_UP_SECONDS


def build_calendar(schedules: List[dict], executions: List[dict],
                   bounds: List[float], now: float) -> Dict[str, list]:
    """Items and per-day summaries for the days between consecutive ``bounds``
    (epoch seconds, ascending: the client's local midnights)."""
    start, end = bounds[0], bounds[-1]
    by_schedule: Dict[str, List[dict]] = defaultdict(list)
    for ex in sorted(executions, key=lambda e: e["at"]):
        by_schedule[ex["schedule_id"]].append(ex)
    used = set()
    items: List[dict] = []

    def item(at, status, schedule=None, ex=None, **extra):
        action = (schedule or {}).get("action") or {}
        run = (ex or {}).get("run") or {}
        return {
            "schedule_id": (schedule or {}).get("id") or (ex or {}).get("schedule_id"),
            "name": (schedule or {}).get("name") or (ex or {}).get("name") or "",
            "agent_id": (ex or {}).get("agent_id") or (schedule or {}).get("agent_id") or "",
            "action_type": action.get("type") or run.get("action_type") or "",
            "at": at,
            "status": status,
            "trigger": (ex or {}).get("trigger") or "scheduled",
            "board_task_id": (ex or {}).get("board_task_id"),
            "run": (ex or {}).get("run"),
            **extra,
        }

    for schedule in schedules:
        sid = str(schedule.get("id") or "")
        enabled = schedule.get("enabled", True) is not False
        created = _created_ts(schedule)
        # Interval slots are projections from the next run. Earlier executions
        # keep their actual timestamps, even inside a future slot's early window.
        mine = (
            [] if _spec(schedule).get("type") == "interval" else by_schedule.get(sid, [])
        )
        on_board = [ex for ex in mine if ex["board_task_id"] is not None]
        try:
            slots = _slots(schedule, start, end, now)
            # Look one slot past end so a catch-up query past midnight cannot
            # steal the next visible period's on-time execution for an earlier missed slot.
            next_after_end = (
                occurrences_between(schedule, end, end + CATCH_UP_SECONDS + EARLY_SECONDS + 1, limit=1)
                if _spec(schedule).get("type") != "interval"
                else []
            )
        except Exception as exc:
            logger.warning(f"[Scheduler] Skipping calendar slots for task {sid}: {exc}")
            continue
        first = 0
        for i, at in enumerate(slots):
            next_slot = slots[i + 1] if i + 1 < len(slots) else (next_after_end[0] if next_after_end else None)
            window_end = min(next_slot, at + 86400) if next_slot is not None else at + 86400
            # Slots ascend, so executions before this slot's window never match again.
            while first < len(mine) and mine[first]["at"] < at - EARLY_SECONDS:
                first += 1
            match = None
            k = first
            while k < len(mine) and mine[k]["at"] < window_end:
                if id(mine[k]) not in used and mine[k]["trigger"] != "manual":
                    # Outside catch-up, leave an early start for the next slot.
                    if (next_slot is not None and mine[k]["at"] > at + CATCH_UP_SECONDS
                            and mine[k]["at"] >= next_slot - EARLY_SECONDS):
                        break
                    match = mine[k]
                    break
                k += 1
            if match is not None:
                used.add(id(match))
                items.append(item(at, match["status"], schedule, match))
            elif not enabled or at < created - 60:
                continue
            elif at > now - CATCH_UP_SECONDS:
                items.append(item(at, "scheduled", schedule))
            else:
                # A manual run after a lost slot, before the next one, makes up for it.
                k = first
                while k < len(mine) and mine[k]["at"] < window_end:
                    ex = mine[k]
                    if id(ex) not in used and ex["trigger"] == "manual" and ex["at"] >= at:
                        match = ex
                        break
                    k += 1
                blocker = _blocker(on_board, at)
                if match is not None:
                    used.add(id(match))
                    items.append(item(at, match["status"], schedule, match, made_up_at=match["at"]))
                elif blocker is not None:
                    items.append(item(at, "skipped", schedule,
                                      blocked_by=blocker["board_task_id"]))
                else:
                    items.append(item(at, "missed", schedule))

    known = {str(s.get("id") or ""): s for s in schedules}
    for ex in executions:
        if id(ex) in used or not (start <= ex["at"] < end):
            continue
        items.append(item(ex["at"], ex["status"], known.get(ex["schedule_id"]), ex))

    for it in items:
        it["day"] = bisect_right(bounds, it["at"]) - 1
    items = [it for it in items if 0 <= it["day"] < len(bounds) - 1]

    groups: Dict[tuple, List[dict]] = defaultdict(list)
    for it in items:
        groups[(it["schedule_id"] or it["name"], it["day"])].append(it)
    shown, summaries = [], []
    for (_, day), group in groups.items():
        if len(group) <= DENSE_PER_DAY:
            shown.extend(group)
            continue
        counts: Dict[str, int] = defaultdict(int)
        for it in group:
            counts[it["status"]] += 1
        first = min(group, key=lambda it: it["at"])
        schedule = known.get(str(first["schedule_id"] or "")) or {}
        summaries.append({
            "schedule_id": first["schedule_id"],
            "name": first["name"],
            "agent_id": first["agent_id"],
            "day": day,
            "count": len(group),
            "counts": dict(counts),
            "first_at": first["at"],
            "every_seconds": _spec(schedule).get("seconds"),
        })
    shown.sort(key=lambda it: it["at"])
    summaries.sort(key=lambda s: (s["day"], s["first_at"]))
    return {"items": shown, "summaries": summaries}
