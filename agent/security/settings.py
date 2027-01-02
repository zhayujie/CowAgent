"""The ``agent_security`` section of config.json.

Each switch is read when it is used, so a change to config.json takes effect
from the next tool call without rebuilding the Agent. A switch is on only when
set to ``true`` and off only when set to ``false``; a list must hold only
strings. Anything else keeps its default.
"""

from __future__ import annotations

import copy
from typing import Any, Dict

CONFIG_KEY = "agent_security"

DEFAULTS: Dict[str, Any] = {
    "mark_external_content": False,
    "sandbox": False,
    "sandbox_mxc": False,
    "sandbox_network": True,
    "sandbox_hidden_paths": [],
}


def _valid(key: str, value: Any) -> bool:
    if isinstance(DEFAULTS[key], bool):
        return isinstance(value, bool)
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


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
            if _valid(key, raw.get(key)):
                merged[key] = copy.deepcopy(raw[key])
    return merged


def is_on(key: str) -> bool:
    raw = _raw()
    return isinstance(raw, dict) and raw.get(key) is True
