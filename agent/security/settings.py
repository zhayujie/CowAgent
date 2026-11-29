"""The ``agent_security`` section of config.json.

Each switch is read when it is used, so a change to config.json takes effect
from the next tool call without rebuilding the Agent. A switch is on only when
set to ``true`` and off only when set to ``false``; anything else keeps its
default.
"""

from __future__ import annotations

import copy
from typing import Any, Dict

CONFIG_KEY = "agent_security"

DEFAULTS: Dict[str, Any] = {
    "mark_external_content": False,
    "sandbox": False,
    "sandbox_network": True,
}


def _raw() -> Any:
    try:
        from config import conf

        return conf().get(CONFIG_KEY)
    except Exception:
        return None


def security_settings() -> Dict[str, Any]:
    """The effective settings, defaults filled in for anything absent."""
    raw = _raw()
    merged = copy.deepcopy(DEFAULTS)
    if isinstance(raw, dict):
        for key in DEFAULTS:
            if isinstance(raw.get(key), bool):
                merged[key] = raw[key]
    return merged


def is_on(key: str) -> bool:
    raw = _raw()
    return isinstance(raw, dict) and raw.get(key) is True
