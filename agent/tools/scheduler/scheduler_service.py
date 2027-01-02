"""
Background scheduler service for executing scheduled tasks
"""

import inspect
import threading
from datetime import datetime, timedelta
from typing import Callable, Optional

from common.log import logger
from agent.tools.scheduler.time_utils import (
    CATCH_UP_WINDOW_SECONDS,
    format_scheduled_time,
    next_cron_occurrence,
    normalize_task_timestamps,
    parse_scheduled_time,
    scheduled_reference_time,
    task_timezone,
)


def _callable_accepts_two_positional(fn: Callable) -> bool:
    """Return True if ``fn`` can be called with two positional args.

    Used to decide whether the execute callback accepts a ``trigger`` argument
    in addition to the task, so we can forward it without breaking older
    single-arg callbacks. Falls back to False if the signature can't be read.
    """
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
        return True
    positional = [
        p for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    return len(positional) >= 2


def _migrate_naive_timestamps(task: dict) -> dict:
    """Normalize persisted scheduling timestamps for one scheduler read.

    Aware values are converted to UTC. Naive values keep their historical
    server-local meaning, unless the task explicitly declares an IANA timezone.
    The store is not rewritten here so upgrading never mutates unrelated tasks.
    """
    return normalize_task_timestamps(task)


class SchedulerService:
    """
    Background service that executes scheduled tasks
    """
    
    def __init__(self, task_store, execute_callback: Callable):
        """
        Initialize scheduler service
        
        Args:
            task_store: TaskStore instance
            execute_callback: Function to call when executing a task
        """
        self.task_store = task_store
        self.execute_callback = execute_callback
        # Whether the callback declares a second positional slot for ``trigger``.
        # Computed once so _execute_task can forward the run source without
        # risking a TypeError-based misdetection at call time.
        self._callback_accepts_trigger = _callable_accepts_two_positional(execute_callback)
        self.running = False
        self.thread = None
        self._stop_event = None
        self._wake_event = None
        self._lock = threading.Lock()
        self._execution_lock = threading.Lock()
        self._active_task_ids = set()
        # Due occurrences that could not claim their task on the last tick.
        self._waiting_runs = set()
        # When a run held the loop past a tick, its start time. The next tick
        # uses it to tell an occurrence we swallowed from one that expired
        # while the process was away; see _is_task_due.
        self._blocked_from = None
    
    def start(self):
        """Start the scheduler service"""
        with self._lock:
            if self.running:
                logger.warning("[Scheduler] Service already running")
                return
            
            self.running = True
            # A fresh worker starts with no blocking run behind it, so an
            # occurrence that expired before the restart stays expired.
            self._blocked_from = None
            self._waiting_runs.clear()
            # Each worker keeps its own stop signal so a restart cannot
            # reactivate a previous worker still finishing a callback.
            self._stop_event = threading.Event()
            self._wake_event = threading.Event()
            self.thread = threading.Thread(
                target=self._run_loop, args=(self._stop_event, self._wake_event), daemon=True
            )
            self.thread.start()
    
    def stop(self):
        """Stop the scheduler service"""
        with self._lock:
            if not self.running:
                return
            
            self.running = False
            self._stop_event.set()
            self._wake_event.set()
            if self.thread:
                self.thread.join(timeout=5)
            logger.info("[Scheduler] Service stopped")
    
    def _run_loop(self, stop_event, wake_event):
        """Main scheduler loop. ``wake_event`` is the worker's own, like its
        stop signal, and stop() sets it too."""
        logger.info("[Scheduler] Scheduler loop started")
        
        while self.running and not stop_event.is_set():
            # Cleared before the check, so a wake() during it brings the next one at once.
            wake_event.clear()
            try:
                self._check_and_execute_tasks()
            except Exception as e:
                logger.error(f"[Scheduler] Error in scheduler loop: {e}")

            wake_event.wait(30)

    def wake(self):
        """Check for due tasks now instead of at the next tick, for a host
        that only lets the process run for a moment when a task comes due."""
        event = self._wake_event
        if event is not None:
            event.set()
    
    def _check_and_execute_tasks(self):
        """Check for due tasks and execute them"""
        now = datetime.now()
        # Consume the window left by the previous tick: only the tick that
        # follows a blocking run may rescue the occurrences it swallowed.
        blocked_from = self._blocked_from
        self._blocked_from = None
        # Carry only occurrences still waiting. Deleted, disabled and edited
        # tasks must not give a later occurrence an unlimited catch-up window.
        waiting, self._waiting_runs = self._waiting_runs, set()
        for candidate in self.task_store.list_tasks(enabled_only=True):
            try:
                claimed = self._claim_due_task(candidate, now, blocked_from, waiting)
                if claimed is None:
                    continue
                task, observed_task = claimed
                try:
                    logger.info(f"[Scheduler] Executing task: {task['id']} - {task['name']}")
                    # Tasks run inline, so this call holds the loop until it
                    # returns; note when, for the next tick's catch-up.
                    if self._blocked_from is None:
                        self._blocked_from = datetime.now()
                    ok = self._execute_task(task)
                    if not ok:
                        # Leave next_run_at as-is so the next loop retries.
                        # Cron tasks within the catch-up window will keep
                        # firing; beyond it _is_task_due will reschedule.
                        logger.warning(
                            f"[Scheduler] Task {task['id']} delivery failed, will retry next tick"
                        )
                        continue

                    next_run = self._calculate_next_run(task, now)
                    last_run_at = format_scheduled_time(scheduled_reference_time(task, now))
                    if next_run:
                        self.task_store.finish_scheduled_run(
                            task['id'], observed_task,
                            {"next_run_at": format_scheduled_time(next_run)},
                            last_run_at=last_run_at,
                        )
                    else:
                        removed = self.task_store.finish_scheduled_run(
                            task['id'], observed_task, None, last_run_at=last_run_at
                        )
                        if removed:
                            logger.info(f"[Scheduler] One-time task completed and removed: {task['id']}")
                finally:
                    self._release_task(task['id'])
            except Exception as e:
                logger.error(f"[Scheduler] Error processing task {candidate.get('id')}: {e}")

    def _claim_due_task(self, candidate, now, blocked_from, waiting):
        """Use the tick snapshot to skip future tasks, then claim against live state."""
        next_run = candidate.get("next_run_at")
        if next_run:
            scheduled_at = parse_scheduled_time(next_run, task_timezone(candidate))
            if scheduled_at > scheduled_reference_time(candidate, now):
                return None

        # An earlier inline callback may have held the loop while this task
        # was edited. Expiry, rescheduling and claiming all depend on seeing
        # the same state as a concurrent editor of this store.
        with self.task_store.lock:
            current = self.task_store.get_task(candidate["id"])
            if current is None or not current.get("enabled", True):
                return None
            task = _migrate_naive_timestamps(current)
            occurrence = (task["id"], task.get("next_run_at"))
            if occurrence not in waiting and not self._is_task_due(task, now, blocked_from):
                return None
            if not self._claim_task(task["id"]):
                # Run now can hold the claim longer than the catch-up window.
                # This occurrence was already due while the service was awake.
                self._waiting_runs.add(occurrence)
                return None
            return task, current

    def run_task_now(self, task_id: str) -> None:
        """Queue one immediate execution without changing the task schedule.

        Disabled and one-time tasks may be run manually for testing. The
        stored ``next_run_at`` remains unchanged, so a manual run never
        consumes or delays the next scheduled occurrence.

        Raises:
            ValueError: if the task does not exist.
            RuntimeError: if the same task is already executing.
        """
        task = self.task_store.get_task(task_id)
        if not task:
            raise ValueError(f"Task '{task_id}' not found")
        task = _migrate_naive_timestamps(task)
        if not self._claim_task(task_id):
            raise RuntimeError(f"Task '{task_id}' is already running")

        def _run():
            try:
                now = scheduled_reference_time(task, datetime.now())
                logger.info(f"[Scheduler] Manually executing task: {task_id} - {task.get('name', '')}")
                ok = self._execute_task(task, trigger="manual")
                if ok:
                    self.task_store.update_task(task_id, {
                        "last_run_at": format_scheduled_time(now),
                        "last_manual_run_at": format_scheduled_time(now),
                    }, missing_ok=True)
                    logger.info(f"[Scheduler] Manual execution completed: {task_id}")
                else:
                    logger.warning(f"[Scheduler] Manual execution failed: {task_id}")
            finally:
                self._release_task(task_id)

        try:
            threading.Thread(
                target=_run,
                daemon=True,
                name=f"scheduler-manual-{task_id}",
            ).start()
        except Exception:
            # No worker will release the claim for the next scheduled run.
            self._release_task(task_id)
            raise

    def _claim_task(self, task_id: str) -> bool:
        """Prevent scheduled and manual runs of the same task from overlapping."""
        with self._execution_lock:
            if task_id in self._active_task_ids:
                return False
            self._active_task_ids.add(task_id)
            return True

    def _release_task(self, task_id: str) -> None:
        with self._execution_lock:
            self._active_task_ids.discard(task_id)
    
    def _is_task_due(self, task: dict, now: datetime, blocked_from=None) -> bool:
        """
        Check if a task is due to run
        
        Args:
            task: Task dictionary
            now: Current datetime
            blocked_from: When the run that held the loop during the previous
                tick started, if one did. Occurrences that became due after
                that point are late because the loop was busy, not because the
                process was away.
            
        Returns:
            True if task should run now
        """
        next_run_str = task.get("next_run_at")
        if not next_run_str:
            # Calculate initial next_run_at
            next_run = self._calculate_next_run(task, now)
            if next_run:
                self.task_store.update_task(task['id'], {
                    "next_run_at": format_scheduled_time(next_run)
                })
                return False
            return False
        
        try:
            reference_now = scheduled_reference_time(task, now)
            next_run = parse_scheduled_time(next_run_str, task_timezone(task))

            if next_run < reference_now:
                time_diff = (reference_now - next_run).total_seconds()
                schedule = task.get("schedule", {})
                schedule_type = schedule.get("type")

                # Catch-up window: fire if we're within 10 minutes of the
                # scheduled tick. Beyond that we'd rather skip than push a
                # stale daily report to the user.
                if time_diff <= CATCH_UP_WINDOW_SECONDS:
                    return True

                # The loop runs every task inline, so one long agent task holds
                # every other occurrence until it returns. An occurrence that
                # came due after that run started missed its tick because of
                # us, not because the process was away: run it late instead of
                # dropping it and rescheduling to the next occurrence.
                if blocked_from is not None and next_run >= scheduled_reference_time(
                    task, blocked_from
                ):
                    logger.info(
                        f"[Scheduler] Task {task['id']} came due while another task "
                        f"was running; running it {int(time_diff)}s late"
                    )
                    return True

                logger.warning(
                    f"[Scheduler] Task {task['id']} is overdue by {int(time_diff)}s, "
                    f"skipping this run"
                )

                if schedule_type == "once":
                    # Nothing comes after a one-time run, so removing the task
                    # would lose it for good. Without a next run it never fires
                    # late, but stays listed as missed: the user can run it by
                    # hand, give it a new time or delete it.
                    self.task_store.update_task(task['id'], {"next_run_at": None})
                    logger.info(f"[Scheduler] One-time task {task['id']} missed its run, kept without a next run")
                    return False

                next_next_run = self._calculate_next_run(task, now)
                if next_next_run:
                    self.task_store.update_task(task['id'], {
                        "next_run_at": format_scheduled_time(next_next_run)
                    })
                    logger.info(f"[Scheduler] Rescheduled task {task['id']} to {next_next_run}")
                return False

            return reference_now >= next_run
        except Exception as e:
            logger.error(
                f"[Scheduler] Failed to evaluate due-state for task "
                f"{task.get('id')} (next_run_at={next_run_str!r}): {e}"
            )
            return False
    
    def _calculate_next_run(self, task: dict, from_time: datetime) -> Optional[datetime]:
        """
        Calculate next run time for a task
        
        Args:
            task: Task dictionary
            from_time: Calculate from this time
            
        Returns:
            Next run datetime or None for one-time tasks
        """
        schedule = task.get("schedule", {})
        schedule_type = schedule.get("type")
        from_time = scheduled_reference_time(task, from_time)

        if schedule_type == "cron":
            # Cron expression
            expression = schedule.get("expression")
            if not expression:
                return None
            
            try:
                return next_cron_occurrence(
                    expression, from_time, task_timezone(task)
                )
            except Exception as e:
                logger.error(f"[Scheduler] Invalid cron expression '{expression}': {e}")
                return None
        
        elif schedule_type == "interval":
            # Interval in seconds
            seconds = schedule.get("seconds", 0)
            if seconds <= 0:
                return None
            return from_time + timedelta(seconds=seconds)
        
        elif schedule_type == "once":
            # One-time task at specific time
            run_at_str = schedule.get("run_at")
            if not run_at_str:
                return None
            
            try:
                run_at = parse_scheduled_time(run_at_str, task_timezone(task))
                if run_at > from_time:
                    return run_at
            except Exception as e:
                logger.error(
                    f"[Scheduler] Failed to parse once-task run_at "
                    f"{run_at_str!r}: {e}"
                )
            return None
        
        return None
    
    def _execute_task(self, task: dict, trigger: str = "scheduled") -> bool:
        """
        Execute a task.

        ``trigger`` records how the run fired — ``"scheduled"`` for the timer
        loop, ``"manual"`` for a user-initiated "run now" — and is forwarded to
        the callback so run history can tell the two sources apart.

        Returns True if delivery succeeded (caller should advance state),
        False if it failed (caller should keep next_run_at so the next
        loop iteration retries). Callback may return None for legacy
        behaviour, treated as success.
        """
        try:
            # Pass ``trigger`` only when the callback declares a slot for it, so
            # older single-arg callbacks keep working. We inspect the signature
            # (rather than catch TypeError) to avoid mistaking a TypeError raised
            # *inside* the callback for an arity mismatch and re-running the task.
            if self._callback_accepts_trigger:
                result = self.execute_callback(task, trigger)
            else:
                result = self.execute_callback(task)
            return False if result is False else True
        except Exception as e:
            logger.error(f"[Scheduler] Error executing task {task['id']}: {e}")
            self.task_store.update_task(task['id'], {
                "last_error": str(e),
                "last_error_at": format_scheduled_time(
                    scheduled_reference_time(task, datetime.now())
                ),
            }, missing_ok=True)
            return False
