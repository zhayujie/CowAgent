"""The ``task`` section of config.json: background tasks and their notices.

``task.enabled`` is the one switch, off by default and set in the config file
only. Off, nothing of the feature is shown, served or stored: no tool is
offered, the console looks as before, the task database is never created and
scheduled tasks keep their old path.
"""

from __future__ import annotations

import copy
from typing import Any, Dict

CONFIG_KEY = "task"

DEFAULTS: Dict[str, Any] = {
    "enabled": False,
    "chat_create": True,
    "max_concurrency": 2,
    "notify_webhook": "",
}

MAX_CONCURRENCY_RANGE = (1, 10)

# Tools that belong to the feature; without it they are not even listed.
TOOL_NAMES = frozenset(("task", "request_approval"))


def _raw() -> Any:
    try:
        from config import conf

        return conf().get(CONFIG_KEY)
    except Exception:
        return None


def task_settings() -> Dict[str, Any]:
    """The effective settings, defaults filled in for anything absent."""
    raw = _raw()
    merged = copy.deepcopy(DEFAULTS)
    if isinstance(raw, dict):
        for key in DEFAULTS:
            if key in raw:
                merged[key] = raw[key]
    merged["enabled"] = merged.get("enabled") is True
    merged["chat_create"] = merged.get("chat_create") is not False
    merged["max_concurrency"] = _clamp_concurrency(merged.get("max_concurrency"))
    merged["notify_webhook"] = str(merged.get("notify_webhook") or "").strip()
    return merged


def is_enabled() -> bool:
    raw = _raw()
    return isinstance(raw, dict) and raw.get("enabled") is True


def chat_create_enabled() -> bool:
    """Whether a conversation may turn a request into a background task. The
    rest of what a conversation does with its tasks stays on regardless."""
    return is_enabled() and task_settings()["chat_create"]


def _clamp_concurrency(value) -> int:
    lo, hi = MAX_CONCURRENCY_RANGE
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = DEFAULTS["max_concurrency"]
    return max(lo, min(hi, n))
