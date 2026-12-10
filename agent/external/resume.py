"""Which engine session each conversation last had, so it can be picked up again.

An engine keeps its own transcript; handing it back the session id after its
process was stopped (idle, a restart) lets it continue with its full context
instead of a summary of the last few messages. One small JSON file, keyed by
Agent and conversation; an entry is only reused for the same command and
working directory.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Dict, Optional

from common.log import logger

MAX_ENTRIES = 200

_lock = threading.Lock()


def _file() -> str:
    # Instance-wide, never under an Agent's workspace: that is where its
    # engine works and would see the file.
    from common.state_dir import system_dir

    return os.path.join(str(system_dir()), "external_sessions.json")


def _key(agent_id: str, root: str) -> str:
    return f"{agent_id}\x1f{root or ''}"


def _read() -> Dict[str, dict]:
    try:
        with open(_file(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(data: Dict[str, dict]) -> None:
    path = _file()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as e:
        logger.debug(f"[ExternalAgent] could not save session ids: {e}")


def recall(agent_id: str, root: str, command: str, cwd: str, context: str = "") -> Optional[str]:
    """The engine session to pick up, if it ran the same program in the same
    place and opened on the same ``context`` (a session started before the
    Agent's persona or memory changed would go on without the change)."""
    with _lock:
        entry = _read().get(_key(agent_id, root))
    if not isinstance(entry, dict):
        return None
    if entry.get("command") != command or entry.get("cwd") != cwd or entry.get("context", "") != context:
        return None
    session_id = entry.get("id")
    return str(session_id) if session_id else None


def remember(agent_id: str, root: str, command: str, cwd: str, session_id: str, context: str = "") -> None:
    with _lock:
        data = _read()
        data[_key(agent_id, root)] = {"id": session_id, "command": command, "cwd": cwd,
                                      "context": context, "at": time.time()}
        if len(data) > MAX_ENTRIES:
            oldest = sorted(data, key=lambda k: (data[k] or {}).get("at") or 0)
            for key in oldest[:len(data) - MAX_ENTRIES]:
                data.pop(key, None)
        _write(data)


def forget(agent_id: str, root: Optional[str] = None) -> None:
    """Drop one conversation's entry, or every entry of ``agent_id`` when ``root`` is None."""
    with _lock:
        data = _read()
        if root is None:
            prefix = f"{agent_id}\x1f"
            keys = [k for k in data if k.startswith(prefix)]
        else:
            keys = [k for k in (_key(agent_id, root),) if k in data]
        if not keys:
            return
        for key in keys:
            data.pop(key, None)
        _write(data)
