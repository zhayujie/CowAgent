"""Tab limit and idle timeout for the browser tool, with deployment-aware defaults.

Containers (managed cloud or a self-hosted Docker image) run the browser
headless with tight memory, and nobody can take it over, so they keep a single
tab and release it quickly. Source installs and the desktop client run a real
window a person can step into, so they allow several tabs and wait longer.

Values are read live from ``tools.browser`` in the running config so a save in
the web console applies to the next browser action without a restart.
"""

from typing import Any, Dict, Optional

from common.deployment import deployment
from common.utils import is_cloud_deployment

MAX_TABS_CEILING = 50
IDLE_TIMEOUT_CEILING_S = 24 * 3600

_CONTAINER_DEFAULTS = {"max_tabs": 1, "idle_timeout": 300}
_LOCAL_DEFAULTS = {"max_tabs": 10, "idle_timeout": 1800}


def is_container_runtime() -> bool:
    return is_cloud_deployment() or deployment() in ("docker", "managed")


def defaults() -> Dict[str, int]:
    return dict(_CONTAINER_DEFAULTS if is_container_runtime() else _LOCAL_DEFAULTS)


def live_config() -> Dict[str, Any]:
    try:
        from config import conf
        return (conf().get("tools") or {}).get("browser") or {}
    except Exception:
        return {}


def parse_max_tabs(value) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number != value and not (isinstance(value, str) and value.strip().isdigit()):
        return None
    if number < 1 or number > MAX_TABS_CEILING:
        return None
    return number


def parse_idle_timeout(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number < 0 or number > IDLE_TIMEOUT_CEILING_S:
        return None
    return number


def _resolve(key: str, parser, tool_config: Optional[Dict[str, Any]]):
    for source in (live_config(), tool_config or {}):
        if source.get(key) is not None:
            parsed = parser(source[key])
            if parsed is not None:
                return parsed
    return defaults()[key]


def max_tabs(tool_config: Optional[Dict[str, Any]] = None) -> int:
    return _resolve("max_tabs", parse_max_tabs, tool_config)


def idle_timeout(tool_config: Optional[Dict[str, Any]] = None) -> float:
    return _resolve("idle_timeout", parse_idle_timeout, tool_config)
