"""SQLite storage for background tasks and the approvals they wait on.

One database for the whole instance (``system/tasks.db``), each row tagged
with the Agent it runs as, like the scheduler's single task file. Schema
changes are limited to adding columns and plain indexes; de-duplication is
done in code inside the same write transaction, never with table constraints.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from common.log import logger

# Task lifecycle
QUEUED = "queued"
RUNNING = "running"
WAITING = "waiting"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"

# Asked to stop while running; becomes cancelled once the run has ended.
STOPPING = "stopping"
TASK_STATUSES = (QUEUED, RUNNING, WAITING, DONE, FAILED, CANCELLED, STOPPING)
ACTIVE_STATUSES = (QUEUED, RUNNING, WAITING, STOPPING)
FINISHED_STATUSES = (DONE, FAILED, CANCELLED)

# ``error_kind`` of a run that used up the per-run step limit (``agent_max_steps``)
ERROR_STEP_LIMIT = "step_limit"

# Where a task came from
SOURCE_MANUAL = "manual"
SOURCE_CHAT = "chat"
SOURCE_SCHEDULE = "schedule"
# Split off by another task's run, one per item it found (see ``parent_id``).
SOURCE_TASK = "task"

NOTIFY_LEVELS = ("all", "action_only", "silent")

# How far back the inbox looks for results not yet read. Older ones stay on
# the board; the window also keeps tasks finished before ``read_at`` existed
# from all turning up unread at once.
UNREAD_RESULT_DAYS = 7

# Approvals: points where a task stopped to ask the user (``request_approval``)
PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
EXPIRED = "expired"

TASK_SESSION_PREFIX = "task_"


def task_session_id(task_id: int) -> str:
    return f"{TASK_SESSION_PREFIX}{task_id}"


def task_id_from_session(session_id: Optional[str]) -> Optional[int]:
    """The task a ``task_<id>`` execution session belongs to, else None."""
    sid = str(session_id or "")
    if not sid.startswith(TASK_SESSION_PREFIX):
        return None
    tail = sid[len(TASK_SESSION_PREFIX):]
    return int(tail) if tail.isdigit() else None


_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        agent_id TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        prompt TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'queued',
        source TEXT NOT NULL DEFAULT 'manual',
        schedule_id TEXT NOT NULL DEFAULT '',
        origin TEXT NOT NULL DEFAULT '{}',
        session_id TEXT NOT NULL DEFAULT '',
        checkpoints TEXT NOT NULL DEFAULT '[]',
        notify_level TEXT NOT NULL DEFAULT 'all',
        pending_input TEXT NOT NULL DEFAULT '',
        pending_display TEXT NOT NULL DEFAULT '',
        result TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        run_count INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0,
        started_at REAL NOT NULL DEFAULT 0,
        finished_at REAL NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_updated ON tasks(updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_finished ON tasks(finished_at)",
    """
    CREATE TABLE IF NOT EXISTS approvals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL DEFAULT 0,
        agent_id TEXT NOT NULL DEFAULT '',
        session_id TEXT NOT NULL DEFAULT '',
        origin TEXT NOT NULL DEFAULT '{}',
        label TEXT NOT NULL DEFAULT '',
        summary TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending',
        decision_note TEXT NOT NULL DEFAULT '',
        decided_via TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL DEFAULT 0,
        decided_at REAL NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status)",
    "CREATE INDEX IF NOT EXISTS idx_approvals_task ON approvals(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_approvals_session ON approvals(session_id)",
    # Who sent a task its follow-ups, where the instance knows its people. The
    # transcript merges what arrives together and does not say.
    """
    CREATE TABLE IF NOT EXISTS task_replies (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL DEFAULT 0,
        member_id TEXT NOT NULL DEFAULT '',
        text TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_task_replies_task ON task_replies(task_id)",
)

# Columns added after the first release, as (table, column, spec); each is
# added once if missing. Columns are only ever added here, never changed.
_ADDED_COLUMNS: tuple = (
    # Input taken by a running round, retained until it settles in case of a restart.
    ("tasks", "claimed_input", "TEXT NOT NULL DEFAULT ''"),
    # When the user last opened the task; a result finished after it is unread.
    ("tasks", "read_at", "REAL NOT NULL DEFAULT 0"),
    # What the task is about, e.g. "github:owner/repo#123": a task is only
    # created once per key. Empty for tasks that name nothing.
    ("tasks", "dedupe_key", "TEXT NOT NULL DEFAULT ''"),
    # The task whose run split this one off, or 0.
    ("tasks", "parent_id", "INTEGER NOT NULL DEFAULT 0"),
    # The ways on an approval offers instead of a plain approve (a JSON list
    # of labels, recommended first), the hint for its note box, and the one
    # the user picked.
    ("approvals", "options", "TEXT NOT NULL DEFAULT '[]'"),
    ("approvals", "note_hint", "TEXT NOT NULL DEFAULT ''"),
    ("approvals", "choice", "TEXT NOT NULL DEFAULT ''"),
    # The model the task asked to run on; empty means its Agent's own.
    ("tasks", "model", "TEXT NOT NULL DEFAULT ''"),
    ("tasks", "provider", "TEXT NOT NULL DEFAULT ''"),
    # Why the last run failed when the console can point somewhere about it
    # (ERROR_STEP_LIMIT); empty otherwise.
    ("tasks", "error_kind", "TEXT NOT NULL DEFAULT ''"),
    # What asked, when not a task's run: empty for ``request_approval``,
    # else the module that settles the decision (e.g. "asset_conflict"),
    # with what it needs to do so as JSON.
    ("approvals", "kind", "TEXT NOT NULL DEFAULT ''"),
    ("approvals", "payload", "TEXT NOT NULL DEFAULT '{}'"),
    # Who set the task up and who settled the approval, where the instance
    # knows its people (see agent.members). The second is their name.
    ("tasks", "member_id", "TEXT NOT NULL DEFAULT ''"),
    # Who its result is for and who settles what it asks, when someone else
    # than whoever set it up. All three copy the origin, for the inbox queries.
    ("tasks", "notify_member_id", "TEXT NOT NULL DEFAULT ''"),
    ("tasks", "approver_id", "TEXT NOT NULL DEFAULT ''"),
    ("approvals", "decided_by", "TEXT NOT NULL DEFAULT ''"),
)

# Indexes on added columns, created once the columns exist.
_ADDED_INDEXES: tuple = (
    "CREATE INDEX IF NOT EXISTS idx_tasks_dedupe_key ON tasks(dedupe_key)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_member ON tasks(member_id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_notify_member ON tasks(notify_member_id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_approver ON tasks(approver_id)",
)

_TASK_FIELDS = (
    "agent_id", "title", "prompt", "status", "source", "schedule_id",
    "origin", "session_id", "checkpoints", "notify_level", "pending_input",
    "pending_display", "result", "error", "error_kind", "run_count", "created_at", "updated_at",
    "started_at", "finished_at",
)


# Whose inbox a result or an approval lands in.
_RESULT_FOR = "COALESCE(NULLIF(notify_member_id, ''), member_id)"


def _origin_people(origin: Optional[dict]) -> Dict[str, str]:
    origin = origin or {}
    named = origin.get("approvers") or [origin.get("approver")]
    return {"notify_member_id": str(origin.get("notify_member") or ""),
            "approver_id": ",".join(str(i) for i in named if i)}


def _inbox_where(inbox: Optional[dict], column: str) -> Tuple[str, List[Any]]:
    """Rows for one inbox (see ``members.inbox_of``), or "" for all of them."""
    if inbox and inbox.get("only"):
        return f"{column} = ?", [inbox["only"]]
    others = list((inbox or {}).get("but") or [])
    if not others:
        return "", []
    return f"{column} NOT IN ({','.join('?' * len(others))})", others


def in_inbox(task: Dict[str, Any], inbox: Optional[dict]) -> bool:
    """The same rule as ``_inbox_where`` for one task's result."""
    if not inbox:
        return True
    person = task.get("notify_member_id") or task.get("member_id") or ""
    return person == inbox["only"] if inbox.get("only") else person not in (inbox.get("but") or ())


def _string_list(value: Any) -> List[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


# Set in the payload of approvals whose notices go by task number.
BY_TASK_NUMBER = "by_task_number"


class TaskStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        with self._lock:
            conn = self._connect()
            try:
                for stmt in _SCHEMA:
                    conn.execute(stmt)
                for table, column, spec in _ADDED_COLUMNS:
                    have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
                    if column not in have:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {spec}")
                for stmt in _ADDED_INDEXES:
                    conn.execute(stmt)
                conn.commit()
            finally:
                conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------------ tasks

    @staticmethod
    def _task_row(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        task = dict(row)
        task.pop("claimed_input", None)  # private to restart recovery
        try:
            task["origin"] = json.loads(task.get("origin") or "{}")
        except Exception:
            task["origin"] = {}
        try:
            checkpoints = json.loads(task.get("checkpoints") or "[]")
        except Exception:
            checkpoints = []
        task["checkpoints"] = _string_list(checkpoints)
        return task

    def create_task(
        self,
        title: str,
        prompt: str,
        agent_id: str = "",
        source: str = SOURCE_MANUAL,
        origin: Optional[dict] = None,
        checkpoints: Optional[List[str]] = None,
        notify_level: str = "all",
        schedule_id: str = "",
        session_id: str = "",
        dedupe_key: str = "",
        parent_id: int = 0,
        model: str = "",
        provider: str = "",
    ) -> Dict[str, Any]:
        """Create a task. With ``dedupe_key``, a task already on the board for
        that key is returned instead, marked ``deduped``; a deleted one no
        longer counts, so deleting a task lets its key be handled again."""
        now = time.time()
        if notify_level not in NOTIFY_LEVELS:
            notify_level = "all"
        dedupe_key = (dedupe_key or "").strip()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if dedupe_key:
                    row = conn.execute(
                        "SELECT id FROM tasks WHERE dedupe_key = ? ORDER BY id DESC LIMIT 1", (dedupe_key,)
                    ).fetchone()
                    if row is not None:
                        conn.rollback()
                        existing = self.get_task(row["id"])
                        existing["deduped"] = True
                        return existing
                cur = conn.execute(
                    """
                    INSERT INTO tasks (agent_id, title, prompt, status, source, schedule_id,
                                       origin, checkpoints, notify_level, dedupe_key, parent_id,
                                       model, provider, member_id, notify_member_id, approver_id,
                                       created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        agent_id or "", (title or "").strip(), prompt or "", QUEUED,
                        source, schedule_id or "",
                        json.dumps(origin or {}, ensure_ascii=False),
                        json.dumps(list(checkpoints or []), ensure_ascii=False), notify_level,
                        dedupe_key, int(parent_id or 0),
                        (model or "").strip(), (provider or "").strip(),
                        str((origin or {}).get("member_id") or ""),
                        *_origin_people(origin).values(), now, now,
                    ),
                )
                task_id = cur.lastrowid
                conn.execute(
                    "UPDATE tasks SET session_id = ? WHERE id = ?",
                    (session_id or task_session_id(task_id), task_id),
                )
                # The scheduler falls back to inline execution if creation raises.
                # Read back the task before commit so a failed read rolls back the enqueue.
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                task = self._task_row(row)
                if task is None:
                    raise RuntimeError(f"Could not read back new task #{task_id}")
                conn.commit()
                return task
            finally:
                conn.close()

    def get_task(self, task_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (int(task_id),)).fetchone()
            finally:
                conn.close()
        return self._task_row(row)

    def find_by_key(self, dedupe_key: str) -> Optional[Dict[str, Any]]:
        """The task created for ``dedupe_key``, if it is still on the board."""
        if not (dedupe_key or "").strip():
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM tasks WHERE dedupe_key = ? ORDER BY id DESC LIMIT 1", (dedupe_key.strip(),)
                ).fetchone()
            finally:
                conn.close()
        return self._task_row(row)

    def list_children(self, parent_id: int, limit: int = 200) -> List[Dict[str, Any]]:
        """The tasks ``parent_id``'s runs split off, oldest first."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE parent_id = ? ORDER BY id LIMIT ?",
                    (int(parent_id), max(1, int(limit))),
                ).fetchall()
            finally:
                conn.close()
        return [self._task_row(r) for r in rows]

    def count_children(self, parent_id: int) -> int:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COUNT(*) FROM tasks WHERE parent_id = ?", (int(parent_id),)).fetchone()
            finally:
                conn.close()
        return int(row[0] if row else 0)

    def existing_ids(self, task_ids) -> set:
        """The ids among ``task_ids`` that are still on the board."""
        ids = set()
        for value in task_ids or ():
            try:
                ids.add(int(value))
            except (TypeError, ValueError):
                continue
        found = set()
        if not ids:
            return found
        ordered = sorted(ids)
        with self._lock:
            conn = self._connect()
            try:
                for i in range(0, len(ordered), 500):
                    chunk = ordered[i:i + 500]
                    marks = ",".join("?" * len(chunk))
                    rows = conn.execute(f"SELECT id FROM tasks WHERE id IN ({marks})", chunk).fetchall()
                    found.update(int(r[0]) for r in rows)
            finally:
                conn.close()
        return found

    @staticmethod
    def _task_filter(statuses, agent_id, source, schedule_id=None, finished_after=None):
        clauses, params = [], []
        if finished_after:
            clauses.append("finished_at >= ?")
            params.append(float(finished_after))
        if statuses:
            statuses = list(statuses)
            clauses.append(f"status IN ({','.join('?' * len(statuses))})")
            params.extend(statuses)
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if source:
            clauses.append("source = ?")
            params.append(source)
        if schedule_id:
            clauses.append("schedule_id = ?")
            params.append(str(schedule_id))
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    def list_tasks(
        self,
        statuses: Optional[Iterable[str]] = None,
        agent_id: Optional[str] = None,
        limit: int = 200,
        source: Optional[str] = None,
        offset: int = 0,
        before: Optional[Tuple[float, int]] = None,
        finished_after: Optional[float] = None,
        schedule_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Most recently updated first. ``before`` (an ``updated_at, id`` pair from
        the last row seen) pages without the gaps an offset leaves when rows move."""
        where, params = self._task_filter(statuses, agent_id, source, schedule_id, finished_after)
        if before is not None:
            where += (" AND " if where else " WHERE ") + "(updated_at < ? OR (updated_at = ? AND id < ?))"
            params.extend([float(before[0]), float(before[0]), int(before[1])])
        sql = f"SELECT * FROM tasks{where} ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        return [self._task_row(r) for r in rows]

    def list_schedule_runs(self, since: float, until: float, limit: int = 5000) -> List[Dict[str, Any]]:
        """Tasks the scheduler started that overlap ``[since, until)``: created
        in it, or created earlier and still going or finished within it."""
        sql = (
            "SELECT * FROM tasks WHERE source = ? AND created_at < ? "
            "AND (created_at >= ? OR finished_at = 0 OR finished_at >= ?) "
            "ORDER BY created_at LIMIT ?"
        )
        params = (SOURCE_SCHEDULE, float(until), float(since), float(since), max(1, int(limit)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        return [self._task_row(r) for r in rows]

    def count_tasks(
        self,
        statuses: Optional[Iterable[str]] = None,
        agent_id: Optional[str] = None,
        source: Optional[str] = None,
        schedule_id: Optional[str] = None,
        finished_after: Optional[float] = None,
    ) -> int:
        where, params = self._task_filter(statuses, agent_id, source, schedule_id, finished_after)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(f"SELECT COUNT(*) FROM tasks{where}", params).fetchone()
            finally:
                conn.close()
        return int(row[0] if row else 0)

    def update_task(self, task_id: int, expect_status: Optional[Iterable[str]] = None,
                    **fields) -> bool:
        """Update a task; with ``expect_status`` only while it is in one of them.

        The status guard is what keeps two actors from both moving the same
        task: the second one's update matches no row and reports False.
        """
        fields = {k: v for k, v in fields.items() if k in _TASK_FIELDS}
        if not fields:
            return False
        if "origin" in fields and not isinstance(fields["origin"], str):
            fields.update(_origin_people(fields["origin"]))
            fields["origin"] = json.dumps(fields["origin"] or {}, ensure_ascii=False)
        if "checkpoints" in fields and not isinstance(fields["checkpoints"], str):
            fields["checkpoints"] = json.dumps(list(fields["checkpoints"] or []), ensure_ascii=False)
        if fields.get("status") == CANCELLED:
            fields["claimed_input"] = ""
        fields["updated_at"] = time.time()
        sets = ", ".join(f"{k} = ?" for k in fields)
        params: List[Any] = list(fields.values())
        sql = f"UPDATE tasks SET {sets} WHERE id = ?"
        params.append(int(task_id))
        if expect_status:
            expect_status = list(expect_status)
            sql += f" AND status IN ({','.join('?' * len(expect_status))})"
            params.extend(expect_status)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(sql, params)
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def append_pending_input(self, task_id: int, text: str, display: str = "",
                             *, reopen_finished: bool = False) -> Optional[str]:
        """Queue input and, for a user follow-up, reopen a task that just finished
        or whose reply the user stopped. A task still stopping takes none."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                if row is None or (reopen_finished and row["status"] == STOPPING):
                    return None
                mode = "queued"
                if reopen_finished and row["status"] == WAITING and self._queue_if_ready(conn, task_id):
                    # Waiting on the user, not an approval: this carries it on.
                    mode = "reopened"
                elif reopen_finished and row["status"] in FINISHED_STATUSES:
                    origin = self._task_row(row)["origin"]
                    origin["follow_up"] = True
                    conn.execute(
                        "UPDATE tasks SET status = ?, error = '', error_kind = '', finished_at = 0, "
                        "origin = ? WHERE id = ?",
                        (QUEUED, json.dumps(origin, ensure_ascii=False), task_id),
                    )
                    mode = "reopened"
                self._append_input(conn, row, text, display)
                conn.commit()
                return mode
            finally:
                conn.close()

    def note_follow_up(self, task_id: int, conversation: dict) -> None:
        """Note the chat that asked this task for more: another conversation
        gets the next result too, and notices quote the asking message."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (int(task_id),)).fetchone()
                if row is None:
                    return
                origin = self._task_row(row)["origin"]
                followers = origin.get("followers") or []
                entry = {"session_id": conversation["session_id"],
                         "channel_type": conversation.get("channel_type") or ""}
                if entry["session_id"] != origin.get("session_id") and entry not in followers:
                    origin["followers"] = followers + [entry]
                if conversation.get("msg_id"):
                    origin["quote"] = {"msg_id": conversation["msg_id"],
                                       "receiver": conversation.get("receiver") or ""}
                conn.execute("UPDATE tasks SET origin = ? WHERE id = ?",
                             (json.dumps(origin, ensure_ascii=False), int(task_id)))
                conn.commit()
            finally:
                conn.close()

    def clear_followers(self, task_id: int) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (int(task_id),)).fetchone()
                if row is None:
                    return
                origin = self._task_row(row)["origin"]
                if origin.pop("followers", None) is None:
                    return
                conn.execute("UPDATE tasks SET origin = ? WHERE id = ?",
                             (json.dumps(origin, ensure_ascii=False), int(task_id)))
                conn.commit()
            finally:
                conn.close()

    def add_reply(self, task_id: int, member_id: str, text: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("INSERT INTO task_replies (task_id, member_id, text, created_at) VALUES (?, ?, ?, ?)",
                             (int(task_id), member_id, text, time.time()))
                conn.commit()
            finally:
                conn.close()

    def list_replies(self, task_id: int) -> List[dict]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT member_id, text, created_at FROM task_replies WHERE task_id = ? ORDER BY id",
                                    (int(task_id),)).fetchall()
            finally:
                conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def _queue_if_ready(conn, task_id: int) -> bool:
        return conn.execute(
            "UPDATE tasks SET status = ? WHERE id = ? AND status = ? AND NOT EXISTS "
            "(SELECT 1 FROM approvals WHERE task_id = ? AND status = ?)",
            (QUEUED, task_id, WAITING, task_id, PENDING),
        ).rowcount > 0

    @staticmethod
    def _append_input(conn, row, text: str, display: str) -> None:
        def join(current, new):
            return f"{current}\n\n{new}" if current else new

        conn.execute(
            "UPDATE tasks SET pending_input = ?, pending_display = ?, updated_at = ? WHERE id = ?",
            (join(row["pending_input"], text), join(row["pending_display"], display or text),
             time.time(), row["id"]),
        )

    def complete_round(self, task_id: int, result: Optional[str], error: str = "",
                       kind: str = "", cancelled: bool = False, *,
                       read_on_done: bool = False) -> Optional[dict]:
        """Settle a round against the approvals and follow-ups present at commit time.
        A ``cancelled`` round (the user stopped its reply) waits for the user."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT pending_input FROM tasks WHERE id = ? AND status = ?", (task_id, RUNNING)
                ).fetchone()
                if row is None:
                    return None
                now = time.time()
                if result is None:
                    # A failed run's approval cards are no longer actionable.
                    conn.execute(
                        "UPDATE approvals SET status = ?, decided_at = ? WHERE task_id = ? AND status = ?",
                        (EXPIRED, now, task_id, PENDING),
                    )
                approval = conn.execute(
                    "SELECT 1 FROM approvals WHERE task_id = ? AND status = ? LIMIT 1", (task_id, PENDING)
                ).fetchone()
                if approval:
                    status = WAITING
                elif row["pending_input"]:
                    status = QUEUED
                elif cancelled:
                    status = WAITING
                elif error or result is None:
                    status = FAILED
                else:
                    status = DONE
                # A step-limit cut keeps where it stopped as its result, like
                # master's _fail(kind, result); any other failure leaves the
                # earlier result alone, and ``error_kind`` names the reason.
                finished = status in FINISHED_STATUSES
                conn.execute(
                    "UPDATE tasks SET status = ?, claimed_input = '', result = COALESCE(?, result), error = ?, "
                    "error_kind = ?, updated_at = ?, finished_at = ?, read_at = COALESCE(?, read_at) WHERE id = ?",
                    (status, result, error[:2000] if status == FAILED else "",
                     kind[:40] if status == FAILED else "",
                     now, now if finished else 0, now if read_on_done and status == DONE else None, task_id),
                )
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                conn.commit()
                return self._task_row(row)
            finally:
                conn.close()

    def take_pending_input(self, task_id: int, run_id: str = "") -> tuple:
        """Move queued input into the running round, keeping a copy for crash recovery."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT pending_input, pending_display FROM tasks WHERE id = ?", (int(task_id),)
                ).fetchone()
                text = (row["pending_input"] if row else "") or ""
                display = (row["pending_display"] if row else "") or ""
                if text or display:
                    claim = json.dumps([run_id, text, display], ensure_ascii=False) if run_id else ""
                    conn.execute(
                        "UPDATE tasks SET pending_input = '', pending_display = '', claimed_input = ? WHERE id = ?",
                        (claim, int(task_id)),
                    )
                    conn.commit()
                return text, display
            finally:
                conn.close()

    def claim_next(self, limit: int, scheduled: Optional[bool] = None, *,
                   exclude_ids: Optional[set] = None) -> List[Dict[str, Any]]:
        """Move up to ``limit`` queued tasks to running; only scheduled ones or
        only the rest when ``scheduled`` says so. A task that has run before
        goes first, since it is back in the queue because someone followed it
        up or decided on it; new tasks then follow, oldest first. Tasks in
        ``exclude_ids`` stay queued without taking up a slot."""
        if limit <= 0:
            return []
        sql = "SELECT id FROM tasks WHERE status = ?"
        params: List[Any] = [QUEUED]
        if scheduled is not None:
            sql += " AND source = ?" if scheduled else " AND source != ?"
            params.append(SOURCE_SCHEDULE)
        sql += " ORDER BY CASE WHEN run_count > 0 THEN 0 ELSE 1 END, updated_at ASC, id ASC LIMIT ?"
        # Look past excluded rows without binding one SQLite parameter per worker.
        params.append(int(limit) + len(exclude_ids or ()))
        claimed = []
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, params).fetchall()
                if exclude_ids:
                    rows = [row for row in rows if row["id"] not in exclude_ids][:limit]
                now = time.time()
                for row in rows:
                    task_id = row["id"]
                    cur = conn.execute(
                        """
                        UPDATE tasks SET status = ?, started_at = ?,
                               updated_at = ?, run_count = run_count + 1
                        WHERE id = ? AND status = ?
                        """,
                        (RUNNING, now, now, task_id, QUEUED),
                    )
                    if cur.rowcount:
                        # The dispatcher can only launch a batch that returns in full.
                        # A failed read must roll back every claim in this transaction.
                        updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                        task = self._task_row(updated)
                        if task is None:
                            raise RuntimeError(f"Could not read back claimed task #{task_id}")
                        claimed.append(task)
                conn.commit()
                return claimed
            finally:
                conn.close()

    def release_unstarted(self, task: dict) -> None:
        """Undo this claim only. A stop that raced with startup has no worker to finish it."""
        with self._lock:
            conn = self._connect()
            try:
                now = time.time()
                conn.execute(
                    """
                    UPDATE tasks SET status = CASE WHEN status = ? THEN ? ELSE ? END,
                        finished_at = CASE WHEN status = ? THEN ? ELSE 0 END,
                        started_at = 0, run_count = run_count - 1, updated_at = ?
                    WHERE id = ? AND status IN (?, ?) AND run_count = ? AND started_at = ?
                    """,
                    (STOPPING, CANCELLED, QUEUED, STOPPING, now, now,
                     task["id"], RUNNING, STOPPING, task["run_count"], task["started_at"]),
                )
                conn.commit()
            finally:
                conn.close()

    def requeue_interrupted(
        self, *, input_stored: Optional[Callable[[dict, str], bool]] = None,
        recovery_note: Optional[Callable[[dict], Tuple[str, str]]] = None,
    ) -> int:
        """Recover interrupted rounds and return the number ready to run again."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM tasks WHERE status = ?", (RUNNING,)).fetchall()
            finally:
                conn.close()

        # Consult the conversation store without holding the task lock. A run
        # may have started but never written the user message to its session.
        recovered = []
        for row in rows:
            task = self._task_row(row)
            text = display = ""
            if row["claimed_input"]:
                run_id, text, display = json.loads(row["claimed_input"])
                if input_stored and input_stored(task, run_id):
                    text = display = ""
            note, shown = recovery_note(task) if recovery_note else ("", "")
            recovered.append((task, text, display, note, shown))

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now = time.time()
                count = 0
                for task, text, display, note, shown in recovered:
                    # Newer follow-ups may have arrived since the interrupted round took its input.
                    pending = conn.execute(
                        "SELECT pending_input, pending_display FROM tasks WHERE id = ? AND status = ? "
                        "AND run_count = ? AND started_at = ?",
                        (task["id"], RUNNING, task["run_count"], task["started_at"]),
                    ).fetchone()
                    if pending is None:
                        continue
                    # A card can be committed before complete_round moves the task
                    # to WAITING. Recheck it together with the recovered input.
                    conn.execute(
                        "UPDATE tasks SET status = ?, updated_at = ?, claimed_input = '', "
                        "pending_input = ?, pending_display = ? WHERE id = ?",
                        (WAITING, now, "\n\n".join(filter(None, (text, pending[0], note))),
                         "\n\n".join(filter(None, (display, pending[1], shown))), task["id"]),
                    )
                    if self._queue_if_ready(conn, task["id"]):
                        count += 1
                # A stopped worker can no longer close cards raised as it wound down.
                conn.execute(
                    "UPDATE approvals SET status = ?, decided_at = ? WHERE status = ? "
                    "AND task_id IN (SELECT id FROM tasks WHERE status = ?)",
                    (EXPIRED, now, PENDING, STOPPING),
                )
                conn.execute(
                    "UPDATE tasks SET status = ?, updated_at = ?, finished_at = ?, claimed_input = '' "
                    "WHERE status = ?", (CANCELLED, now, now, STOPPING),
                )
                conn.commit()
                return count
            finally:
                conn.close()

    def delete_task(self, task_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM tasks WHERE id = ?", (int(task_id),))
                conn.execute("DELETE FROM approvals WHERE task_id = ?", (int(task_id),))
                conn.execute("DELETE FROM task_replies WHERE task_id = ?", (int(task_id),))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ---------------------------------------------------------- unread results

    @staticmethod
    def _unread_where(inbox: Optional[dict] = None):
        """Finished (done or failed) within the window, after the user last
        opened it, and not set to stay silent. A task that runs again finishes
        later than it was read, so its new result counts as unread."""
        where = "status IN (?, ?) AND finished_at >= ? AND read_at < finished_at AND notify_level != ?"
        params = [DONE, FAILED, time.time() - UNREAD_RESULT_DAYS * 86400, "silent"]
        mine, people = _inbox_where(inbox, _RESULT_FOR)
        if mine:
            where, params = f"{where} AND {mine}", [*params, *people]
        return where, params

    def list_unread_results(self, limit: int = 30,
                            before: Optional[Tuple[float, int]] = None,
                            inbox: Optional[dict] = None) -> List[Dict[str, Any]]:
        """Latest finished first; ``before`` is the ``finished_at, id`` of the last one seen.
        ``inbox`` keeps to one person's (see ``members.inbox_of``)."""
        where, params = self._unread_where(inbox)
        if before is not None:
            where += " AND (finished_at < ? OR (finished_at = ? AND id < ?))"
            params.extend([float(before[0]), float(before[0]), int(before[1])])
        params.append(max(1, int(limit)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT * FROM tasks WHERE {where} ORDER BY finished_at DESC, id DESC LIMIT ?", params
                ).fetchall()
            finally:
                conn.close()
        return [self._task_row(r) for r in rows]

    def count_unread_results(self, inbox: Optional[dict] = None) -> int:
        where, params = self._unread_where(inbox)
        with self._lock:
            conn = self._connect()
            try:
                return conn.execute(f"SELECT COUNT(*) FROM tasks WHERE {where}", params).fetchone()[0]
            finally:
                conn.close()

    def mark_read(self, task_id: Optional[int] = None, inbox: Optional[dict] = None) -> int:
        """Mark one task's result read, or every unread one when ``task_id`` is
        None. Leaves ``updated_at`` alone so the board keeps its order."""
        now = time.time()
        if task_id is None:
            where, params = self._unread_where(inbox)
        else:
            where, params = "id = ? AND read_at < finished_at", [int(task_id)]
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(f"UPDATE tasks SET read_at = ? WHERE {where}", [now, *params])
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def count_by_status(self) -> Dict[str, int]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT status, COUNT(*) AS n FROM tasks GROUP BY status"
                ).fetchall()
            finally:
                conn.close()
        counts = {s: 0 for s in TASK_STATUSES}
        for row in rows:
            counts[row["status"]] = row["n"]
        return counts

    # -------------------------------------------------------------- approvals

    @staticmethod
    def _approval_row(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        appr = dict(row)
        try:
            appr["origin"] = json.loads(appr.get("origin") or "{}")
        except Exception:
            appr["origin"] = {}
        try:
            options = json.loads(appr.get("options") or "[]")
        except Exception:
            options = []
        appr["options"] = [str(o) for o in options] if isinstance(options, list) else []
        try:
            payload = json.loads(appr.get("payload") or "{}")
        except Exception:
            payload = {}
        appr["payload"] = payload if isinstance(payload, dict) else {}
        return appr

    def create_approval(
        self,
        task_id: int,
        label: str,
        summary: str = "",
        agent_id: str = "",
        session_id: str = "",
        origin: Optional[dict] = None,
        options: Optional[List[str]] = None,
        note_hint: str = "",
        kind: str = "",
        payload: Optional[dict] = None,
    ) -> Dict[str, Any]:
        """Open an approval, or return the pending one asking the same thing.

        A model that asks again while it waits would otherwise file a second
        card for one decision.
        """
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    """
                    SELECT * FROM approvals
                    WHERE status = ? AND session_id = ? AND label = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (PENDING, session_id or "", label or ""),
                ).fetchone()
                if existing is not None:
                    return self._approval_row(existing)
                cur = conn.execute(
                    """
                    INSERT INTO approvals (task_id, agent_id, session_id, origin, label, summary,
                                           options, note_hint, kind, payload, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(task_id or 0), agent_id or "", session_id or "",
                        json.dumps(origin or {}, ensure_ascii=False),
                        label or "", summary or "",
                        json.dumps(list(options or []), ensure_ascii=False), note_hint or "",
                        kind or "", json.dumps(dict(payload or {}, **{BY_TASK_NUMBER: True}), ensure_ascii=False),
                        PENDING, now,
                    ),
                )
                conn.commit()
                approval_id = cur.lastrowid
            finally:
                conn.close()
        created = self.get_approval(approval_id)
        created["is_new"] = True
        return created

    def get_approval(self, approval_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM approvals WHERE id = ?", (int(approval_id),)
                ).fetchone()
            finally:
                conn.close()
        return self._approval_row(row)

    def list_approvals(
        self,
        status: Optional[str] = None,
        task_id: Optional[int] = None,
        limit: int = 200,
        before_id: Optional[int] = None,
        inbox: Optional[dict] = None,
    ) -> List[Dict[str, Any]]:
        """Newest first; ``before_id`` is the id of the last one seen.
        ``inbox`` keeps to one person's (see ``members.inbox_of``)."""
        sql = "SELECT * FROM approvals"
        clauses, params = [], []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if task_id is not None:
            clauses.append("task_id = ?")
            params.append(int(task_id))
        if before_id is not None:
            clauses.append("id < ?")
            params.append(int(before_id))
        mine, people = self._approval_inbox_where(inbox)
        if mine:
            clauses.append(mine)
            params.extend(people)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        return [self._approval_row(r) for r in rows]

    def _approval_inbox_where(self, inbox: Optional[dict]) -> Tuple[str, List[Any]]:
        """Approvals in one inbox: those of tasks its person is an approver
        of. Who that is depends on which accounts are still around."""
        only = (inbox or {}).get("only")
        others = set((inbox or {}).get("but") or [])
        if not only and not others:
            return "", []
        from agent.members import approvers_of

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, origin FROM tasks WHERE id IN (SELECT task_id FROM approvals)").fetchall()
            finally:
                conn.close()
        found = []
        for row in rows:
            approvers = approvers_of(json.loads(row["origin"] or "{}"))
            if (only in approvers) if only else others.intersection(approvers):
                found.append(int(row["id"]))
        ids = ",".join(map(str, found)) or "NULL"
        # The owner keeps those of no task at all: nobody else would see them.
        return f"task_id {'IN' if only else 'NOT IN'} ({ids})", []

    def count_pending(self, inbox: Optional[dict] = None) -> int:
        sql, params = "SELECT COUNT(*) FROM approvals WHERE status = ?", [PENDING]
        mine, people = self._approval_inbox_where(inbox)
        if mine:
            sql += f" AND {mine}"
            params.extend(people)
        with self._lock:
            conn = self._connect()
            try:
                return conn.execute(sql, params).fetchone()[0]
            finally:
                conn.close()

    def pending_for_task(self, task_id: int) -> List[Dict[str, Any]]:
        return self.list_approvals(status=PENDING, task_id=task_id)

    def tasks_awaiting_approval(self, task_ids) -> set:
        """Which of ``task_ids`` have an approval still pending."""
        ids = [int(i) for i in task_ids]
        if not ids:
            return set()
        with self._lock:
            conn = self._connect()
            try:
                found = set()
                for start in range(0, len(ids), 500):
                    chunk = ids[start:start + 500]
                    rows = conn.execute(
                        f"SELECT DISTINCT task_id FROM approvals WHERE status = ? "
                        f"AND task_id IN ({','.join('?' * len(chunk))})",
                        (PENDING, *chunk),
                    ).fetchall()
                    found.update(row[0] for row in rows)
                return found
            finally:
                conn.close()

    def decide_approval(
        self,
        approval_id: int,
        status: str,
        note: str = "",
        via: str = "",
        choice: str = "",
        *,
        task_input: Optional[Tuple[str, str]] = None,
        by: str = "",
    ) -> bool:
        """Commit the decision and its task input together, only once."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE approvals SET status = ?, decision_note = ?, decided_via = ?, choice = ?,
                                         decided_by = ?, decided_at = ?
                    WHERE id = ? AND status = ?
                    """,
                    (status, note or "", via or "", choice or "", by or "", time.time(), int(approval_id), PENDING),
                )
                if cur.rowcount and task_input:
                    # complete_round must see either the pending card or its answer.
                    task = conn.execute(
                        "SELECT * FROM tasks WHERE id = (SELECT task_id FROM approvals WHERE id = ?) "
                        "AND status IN (?, ?, ?)",
                        (int(approval_id), RUNNING, WAITING, QUEUED),
                    ).fetchone()
                    if task is not None:
                        self._append_input(conn, task, *task_input)
                        if task["status"] == WAITING:
                            self._queue_if_ready(conn, task["id"])
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def retarget_pending(self, task_id: int, origin: dict, merge=None) -> List[Dict[str, Any]]:
        """Point a task's open approvals at a new origin; returns them.
        ``merge(old, new)`` can carry something over from each one's old origin."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, origin FROM approvals WHERE task_id = ? AND status = ?",
                    (int(task_id), PENDING),
                ).fetchall()
                for row in rows:
                    new = origin or {}
                    if merge is not None:
                        new = merge(json.loads(row["origin"] or "{}"), new)
                    conn.execute("UPDATE approvals SET origin = ? WHERE id = ?",
                                 (json.dumps(new, ensure_ascii=False), row["id"]))
                conn.commit()
            finally:
                conn.close()
        return self.pending_for_task(task_id)

    def expire_for_task(self, task_id: int) -> int:
        """Close every open approval of a task that will not run again."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE approvals SET status = ?, decided_at = ? WHERE task_id = ? AND status = ?",
                    (EXPIRED, time.time(), int(task_id), PENDING),
                )
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def expire_for_session(self, session_id: str) -> int:
        """Close every open approval filed under ``session_id``."""
        if not session_id:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE approvals SET status = ?, decided_at = ? WHERE session_id = ? AND status = ?",
                    (EXPIRED, time.time(), session_id, PENDING),
                )
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def count_pending_kind(self, kind: str) -> int:
        with self._lock:
            conn = self._connect()
            try:
                return conn.execute(
                    "SELECT COUNT(*) FROM approvals WHERE status = ? AND kind = ?", (PENDING, kind)
                ).fetchone()[0]
            finally:
                conn.close()

    def recent_decision(self, session_id: str, label: str,
                        within_seconds: float = 1800) -> Optional[Dict[str, Any]]:
        """The latest settled answer to this same question in this session.

        Lets a model that asks again after the user decided carry on with
        that decision instead of asking twice.
        """
        if not session_id:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT * FROM approvals
                    WHERE session_id = ? AND label = ? AND status IN (?, ?)
                          AND decided_at >= ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (session_id, label or "", APPROVED, REJECTED, time.time() - within_seconds),
                ).fetchone()
            finally:
                conn.close()
        return self._approval_row(row)


_store: Optional[TaskStore] = None
_store_lock = threading.Lock()


def get_task_store() -> TaskStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                from common.state_dir import system_dir

                path = str(system_dir(ensure=True) / "tasks.db")
                _store = TaskStore(path)
                logger.debug(f"[Task] Store opened: {path}")
    return _store

