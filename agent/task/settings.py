"""The ``task`` section of config.json: background tasks and their notices.

Everything defaults to off. With ``enabled`` false nothing in this package
runs: no tool is offered, no call is gated and scheduled tasks keep their
old path.
"""

from __future__ import annotations

import copy
import threading
from typing import Any, Dict

from common.log import logger

CONFIG_KEY = "task"

DEFAULTS: Dict[str, Any] = {
    "enabled": False,
    "chat_create": True,
    "max_concurrency": 2,
    "notify_webhook": "",
}

MAX_CONCURRENCY_RANGE = (1, 10)

_save_lock = threading.Lock()


def task_settings() -> Dict[str, Any]:
    """The effective settings, defaults filled in for anything absent."""
    try:
        from config import conf

        raw = conf().get(CONFIG_KEY)
    except Exception:
        raw = None
    merged = copy.deepcopy(DEFAULTS)
    if isinstance(raw, dict):
        for key in DEFAULTS:
            if key in raw:
                merged[key] = raw[key]
    merged["enabled"] = bool(merged.get("enabled"))
    merged["chat_create"] = merged.get("chat_create") is not False
    merged["max_concurrency"] = _clamp_concurrency(merged.get("max_concurrency"))
    merged["notify_webhook"] = str(merged.get("notify_webhook") or "").strip()
    return merged


def is_enabled() -> bool:
    try:
        from config import conf

        raw = conf().get(CONFIG_KEY)
    except Exception:
        return False
    return isinstance(raw, dict) and bool(raw.get("enabled"))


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


def save_task_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    """Merge ``updates`` into the ``task`` section, persist it, publish it.

    The file is written first and the live config updated after, so a failed
    write changes nothing.
    """
    from config import conf, get_data_root
    import os

    from channel.web.core._common import (
        _read_config_file_for_write,
        _write_config_file_for_write,
    )

    with _save_lock:
        current = task_settings()
        if "enabled" in updates:
            current["enabled"] = bool(updates["enabled"])
        if "chat_create" in updates:
            current["chat_create"] = bool(updates["chat_create"])
        if "max_concurrency" in updates:
            current["max_concurrency"] = _clamp_concurrency(updates["max_concurrency"])
        if "notify_webhook" in updates:
            current["notify_webhook"] = str(updates["notify_webhook"] or "").strip()

        file_cfg = _read_config_file_for_write()
        section = dict(file_cfg.get(CONFIG_KEY) or {})
        section.update(current)
        file_cfg[CONFIG_KEY] = section
        _write_config_file_for_write(os.path.join(get_data_root(), "config.json"), file_cfg)
        conf()[CONFIG_KEY] = section
        logger.info(f"[Task] Settings updated: {sorted(updates.keys())}")
        return task_settings()
