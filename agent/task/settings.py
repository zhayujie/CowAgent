"""The ``task`` section of config.json: background tasks and their notices.

The board, the tasks added on it and scheduled runs handed to it need no
switch. ``chat_create`` decides whether a conversation may start tasks with
the task tool, and ``max_concurrency`` how many tasks run at once; the board
edits both. ``notify_webhook`` is set in the config file only.
"""

from __future__ import annotations

import copy
import os
from typing import Any, Dict

from common.log import logger

CONFIG_KEY = "task"

DEFAULTS: Dict[str, Any] = {
    "chat_create": True,
    "max_concurrency": 5,
    "notify_webhook": "",
}

MAX_CONCURRENCY_RANGE = (1, 99)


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
    merged["chat_create"] = merged.get("chat_create") is not False
    merged["max_concurrency"] = _clamp_concurrency(merged.get("max_concurrency"))
    merged["notify_webhook"] = str(merged.get("notify_webhook") or "").strip()
    return merged


def chat_create_enabled() -> bool:
    return task_settings()["chat_create"]


def _clamp_concurrency(value) -> int:
    lo, hi = MAX_CONCURRENCY_RANGE
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = DEFAULTS["max_concurrency"]
    return max(lo, min(hi, n))


def save_task_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    """Merge the board's settings into the ``task`` section and persist it.

    The file is written first and the live config updated after, so a failed
    write changes nothing. Keys the board does not own are kept as they are.
    """
    from channel.web.api.config import _settings_save_lock
    from channel.web.core._common import _read_config_file_for_write, _write_config_file_for_write
    from config import conf, get_data_root

    changes: Dict[str, Any] = {}
    if "chat_create" in updates:
        changes["chat_create"] = updates["chat_create"] is not False
    if "max_concurrency" in updates:
        changes["max_concurrency"] = _clamp_concurrency(updates["max_concurrency"])
    if not changes:
        return task_settings()
    with _settings_save_lock:
        file_cfg = _read_config_file_for_write()
        section = file_cfg.get(CONFIG_KEY)
        section = dict(section) if isinstance(section, dict) else {}
        section.update(changes)
        file_cfg[CONFIG_KEY] = section
        _write_config_file_for_write(os.path.join(get_data_root(), "config.json"), file_cfg)
        conf()[CONFIG_KEY] = section
    logger.info(f"[Task] Settings updated: {changes}")
    return task_settings()
