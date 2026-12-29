"""A line for every call that names a remote host: who, where, what, outcome.

One JSON object per line. File contents and command output are left out, and
known credentials are masked. The file is instance-wide, so one place answers
what was done to a server whichever Agent did it.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Optional

from common.log import logger
from common.runtime_identity import current_identity
from common.state_dir import ssh_audit_file

MAX_BYTES = 5 * 1024 * 1024
_TARGET_LIMIT = 4000

_lock = threading.Lock()


def record(host: str, action: str, target: str, outcome: str, duration: float,
           exit_code: Optional[int] = None) -> None:
    """Append one entry. Never raises: the call it describes already happened."""
    try:
        from agent.tools.utils.credentials import redact_secrets

        identity = current_identity()
        target = redact_secrets(target)
        entry = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "agent": identity.agent_id or "",
            "user": identity.user_id or "",
            "session": identity.session_id or "",
            "host": host,
            "action": action,
            "target": target if len(target) <= _TARGET_LIMIT else target[:_TARGET_LIMIT] + "…",
            "outcome": outcome,
            "exit_code": exit_code,
            "duration_ms": int(duration * 1000),
        }
        line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8", errors="replace")
        path = ssh_audit_file(ensure=True)
        with _lock:
            if path.exists() and path.stat().st_size + len(line) > MAX_BYTES:
                os.replace(path, path.with_name(path.name + ".1"))
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "ab") as f:
                f.write(line)
    except Exception as e:
        logger.warning(f"[SSH] Could not write the audit log: {e}")
