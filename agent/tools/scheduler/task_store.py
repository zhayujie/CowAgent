"""
Task storage management for scheduler
"""

import json
import os
import threading
from datetime import datetime
from typing import Dict, List, Optional
from agent.tools.scheduler.time_utils import (
    CATCH_UP_WINDOW_SECONDS,
    parse_scheduled_time,
    scheduled_reference_time,
    task_timezone,
)
from common.atomic_write import write_text_atomic
from common.log import logger
from common.utils import expand_path


_store_locks = {}
_store_locks_guard = threading.Lock()


def _lock_for_path(store_path: str):
    normalized_path = os.path.normcase(os.path.realpath(store_path))
    with _store_locks_guard:
        return _store_locks.setdefault(normalized_path, threading.RLock())


def _read_tasks(path: str):
    """Return ``(raw_text, tasks)`` from a store file, raising if it is unusable."""
    # utf-8-sig: Notepad may start a hand-edited file with a BOM.
    with open(path, 'r', encoding='utf-8-sig') as f:
        text = f.read()
    data = json.loads(text)
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, dict) or any(not isinstance(task, dict) for task in tasks.values()):
        raise ValueError(f"invalid task store payload: {path}")
    return text, tasks


def _is_expired_once(task: dict) -> bool:
    """True if this one-time task's run time is too far past for it to still run."""
    schedule = task.get("schedule")
    if not isinstance(schedule, dict) or schedule.get("type") != "once":
        return False
    # The scheduler clears next_run_at when it records the run as missed.
    next_run = task.get("next_run_at") or schedule.get("run_at")
    if not next_run:
        return False
    try:
        run_at = parse_scheduled_time(next_run, task_timezone(task))
    except (TypeError, ValueError, KeyError):
        # An unreadable time is never due, so enabling it removes nothing.
        return False
    now = scheduled_reference_time(task, datetime.now())
    return (now - run_at).total_seconds() > CATCH_UP_WINDOW_SECONDS


class _DescStr:
    """Sort a string descending inside an otherwise-ascending sort key tuple.

    Lets ``sort_key`` mix an ascending rank (enabled-first) with a descending
    field (newest ``created_at`` on top) in one ``sort`` call, without a second
    pass or reversing the whole list.
    """

    __slots__ = ("value",)

    def __init__(self, value: str):
        self.value = value or ""

    def __lt__(self, other: "_DescStr") -> bool:
        # Reversed comparison => larger (later) strings sort first.
        return self.value > other.value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _DescStr) and self.value == other.value


class TaskStore:
    """
    Manages persistent storage of scheduled tasks
    """
    
    def __init__(self, store_path: str = None):
        """
        Initialize task store
        
        Args:
            store_path: Path to tasks.json file. Defaults to ~/cow/scheduler/tasks.json
        """
        if store_path is None:
            # Default to ~/cow/scheduler/tasks.json
            home = expand_path("~")
            store_path = os.path.join(home, "cow", "scheduler", "tasks.json")
        
        self.store_path = store_path
        self.lock = _lock_for_path(store_path)
        self._ensure_store_dir()
    
    def _ensure_store_dir(self):
        """Ensure the storage directory exists"""
        store_dir = os.path.dirname(self.store_path) or "."
        os.makedirs(store_dir, exist_ok=True)
    
    def load_tasks(self, strict: bool = False) -> Dict[str, dict]:
        """
        Load all tasks from storage
        
        Returns:
            Dictionary of task_id -> task_data. An unreadable store reads as
            empty, or raises ValueError when ``strict``.
        """
        with self.lock:
            if not os.path.exists(self.store_path) and not os.path.exists(f"{self.store_path}.bak"):
                return {}
            
            try:
                return _read_tasks(self.store_path)[1]
            except Exception as e:
                print(f"Error loading tasks: {e}")

            try:
                backup_text, tasks = _read_tasks(f"{self.store_path}.bak")
            except Exception as e:
                print(f"Error loading task backup: {e}")
                if strict:
                    raise ValueError(f"unrecoverable task store: {self.store_path}") from e
                return {}

            # Repair the primary before a later save copies it into .bak.
            # Otherwise a new task would overwrite the only good backup.
            try:
                write_text_atomic(self.store_path, backup_text)
            except Exception as e:
                print(f"Error restoring task store from backup: {e}")
            return tasks
    
    def save_tasks(self, tasks: Dict[str, dict]):
        """
        Save all tasks to storage
        
        Args:
            tasks: Dictionary of task_id -> task_data
        """
        with self.lock:
            try:
                # Create backup. The store is written as UTF-8 below and read
                # back as UTF-8 in load_tasks(), so the copy has to go through
                # the same codec: with the platform default it is decoded
                # through the wrong one on Windows (cp936 on a zh-CN box), and
                # the backup ends up either mojibake or -- since the open() for
                # writing already truncated it -- an empty file where a usable
                # one used to be.
                if os.path.exists(self.store_path):
                    backup_path = f"{self.store_path}.bak"
                    try:
                        # A failed recovery can leave the primary corrupt.
                        # Never replace the usable backup with that primary.
                        previous, _ = _read_tasks(self.store_path)
                        write_text_atomic(backup_path, previous)
                    except Exception:
                        pass

                # Save tasks
                data = {
                    "version": 1,
                    "updated_at": datetime.now().isoformat(),
                    "tasks": tasks
                }

                write_text_atomic(
                    self.store_path, json.dumps(data, ensure_ascii=False, indent=2)
                )
            except Exception as e:
                print(f"Error saving tasks: {e}")
                raise
    
    def add_task(self, task: dict) -> bool:
        """
        Add a new task
        
        Args:
            task: Task data dictionary
            
        Returns:
            True if successful
        """
        with self.lock:
            # Strict: saving over a store that failed to load would erase it.
            tasks = self.load_tasks(strict=True)
            task_id = task.get("id")

            if not task_id:
                raise ValueError("Task must have an 'id' field")

            if task_id in tasks:
                raise ValueError(f"Task with id '{task_id}' already exists")

            tasks[task_id] = task
            self.save_tasks(tasks)
        return True
    
    def update_task(self, task_id: str, updates: dict, *, missing_ok: bool = False) -> bool:
        """
        Update an existing task
        
        Args:
            task_id: Task ID
            updates: Dictionary of fields to update
            missing_ok: Skip the update if the task has been deleted
            
        Returns:
            True if updated, or False if missing and missing_ok is set
        """
        with self.lock:
            tasks = self.load_tasks()

            if task_id not in tasks:
                if missing_ok:
                    return False
                raise ValueError(f"Task '{task_id}' not found")

            tasks[task_id].update(updates)
            tasks[task_id]["updated_at"] = datetime.now().isoformat()

            self.save_tasks(tasks)
        return True
    
    def finish_scheduled_run(self, task_id: str, expected: dict,
                             updates: Optional[dict], *, last_run_at: str) -> bool:
        """Advance/remove only the scheduling state the completed run observed.

        A user can edit or delete a task while its callback is running. Compare
        under the store lock so completion cannot overwrite a newer schedule.
        ``updates=None`` consumes an unchanged one-time task. If its schedule
        changed, retain that edit but record that the previous run completed.
        """
        with self.lock:
            tasks = self.load_tasks()
            current = tasks.get(task_id)
            if current is None:
                return False
            if any(
                current.get(key) != expected.get(key)
                for key in ("schedule", "next_run_at")
            ):
                current["last_run_at"] = last_run_at
                current["updated_at"] = datetime.now().isoformat()
                self.save_tasks(tasks)
                logger.debug(
                    f"[Scheduler] Task {task_id} changed during execution; "
                    "recorded completion without advancing its edited schedule"
                )
                return False
            if updates is None:
                del tasks[task_id]
            else:
                current.update(updates)
                current["last_run_at"] = last_run_at
                current["updated_at"] = datetime.now().isoformat()
            self.save_tasks(tasks)
            return True

    def delete_task(self, task_id: str) -> bool:
        """
        Delete a task
        
        Args:
            task_id: Task ID
            
        Returns:
            True if successful
        """
        with self.lock:
            tasks = self.load_tasks()

            if task_id not in tasks:
                raise ValueError(f"Task '{task_id}' not found")

            del tasks[task_id]
            self.save_tasks(tasks)
        return True
    
    def get_task(self, task_id: str) -> Optional[dict]:
        """
        Get a specific task
        
        Args:
            task_id: Task ID
            
        Returns:
            Task data or None if not found
        """
        tasks = self.load_tasks()
        return tasks.get(task_id)
    
    def list_tasks(self, enabled_only: bool = False, agent_id: str = None) -> List[dict]:
        """
        List all tasks

        Args:
            enabled_only: If True, only return enabled tasks
            agent_id: If given, only return tasks owned by this Agent. Ownership
                is the task's *effective* owner: for an IM task that is the
                delivery instance's current binding (so re-binding a channel
                re-buckets its tasks with no data change), else the stored
                ``agent_id``, else the default Agent. This keeps the per-Agent
                list identical to what actually runs.

        Returns:
            List of task dictionaries
        """
        tasks = self.load_tasks()
        task_list = list(tasks.values())

        if enabled_only:
            task_list = [t for t in task_list if t.get("enabled", True)]

        if agent_id:
            from agent.tools.scheduler.integration import effective_task_agent_id
            default_id = ""
            try:
                from agent.registry import get_agent_registry
                default_id = get_agent_registry().default_agent_id
            except Exception:
                pass
            task_list = [
                t for t in task_list
                if (effective_task_agent_id(t) or default_id) == agent_id
            ]
        
        # Enabled tasks first, then newest-created on top (a task the user just
        # created should sit at the head of the list rather than wherever its
        # next_run_at happens to fall). created_at is an ISO string so a plain
        # string compare orders it chronologically; a legacy task missing it
        # sorts last within its group.
        def sort_key(t):
            enabled = t.get("enabled", True)
            created = t.get("created_at") or ""
            # Negate the created_at ordering for descending: pair the enabled
            # rank (ascending) with the created string reversed via a wrapper.
            return (0 if enabled else 1, _DescStr(created))

        task_list.sort(key=sort_key)

        return task_list
    
    def enable_task(self, task_id: str, enabled: bool = True) -> bool:
        """
        Enable or disable a task
        
        Args:
            task_id: Task ID
            enabled: True to enable, False to disable
            
        Returns:
            True if successful

        Raises:
            ValueError: if the task is missing, or is a one-time task whose
                run time has passed, which would never run.
        """
        with self.lock:
            if enabled:
                task = self.get_task(task_id)
                if task and not task.get("enabled", True) and _is_expired_once(task):
                    raise ValueError(
                        f"Task '{task_id}' is a one-time task whose run time has passed; "
                        "set a new time instead"
                    )
            return self.update_task(task_id, {"enabled": enabled})
