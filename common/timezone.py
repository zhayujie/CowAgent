"""Shared IANA timezone helpers for memory, prompts, time tools, and scheduler.

When ``timezone`` is set in ``config.json`` (or via the ``TIMEZONE`` env var),
dates, times, and default task schedules follow that IANA zone with full DST
rules. When empty/unset, callers keep their legacy server-local behavior.
"""

from datetime import datetime, timezone, tzinfo
from typing import Optional

from common.log import logger

# zoneinfo joined the standard library in Python 3.9. Without it, only named
# IANA timezones are unavailable; legacy server-local behavior keeps working.
try:
    from zoneinfo import ZoneInfo
except ImportError:
    try:
        from backports.zoneinfo import ZoneInfo
    except ImportError:
        ZoneInfo = None

UTC = timezone.utc

# Invalid configured names already warned about; the setting is read on every
# scheduler tick, so each bad value is logged once.
_warned_invalid = set()


def resolve_timezone(name=None):
    """Resolve an optional IANA name, defaulting to the server-local zone."""
    if name is None:
        return datetime.now().astimezone().tzinfo
    if not isinstance(name, str) or not name.strip():
        raise ValueError("timezone must be a non-empty IANA name")
    if ZoneInfo is None:
        raise ValueError(
            "IANA timezones require Python 3.9+ or the backports.zoneinfo package"
        )
    return ZoneInfo(name.strip())


def get_configured_timezone_name() -> Optional[str]:
    """Return the configured IANA timezone name from config, or None if unset."""
    try:
        from config import conf
        raw = conf().get("timezone", "")
    except Exception:
        return None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def configured_timezone() -> Optional[tzinfo]:
    """Resolve the configured ``timezone`` setting, or None for server-local.

    An invalid configured value logs a warning and falls back to None so a typo
    in config.json does not break memory, prompts, or scheduling.
    """
    name = get_configured_timezone_name()
    if not name:
        return None
    try:
        return resolve_timezone(name)
    except Exception as e:
        if name not in _warned_invalid:
            _warned_invalid.add(name)
            logger.warning(
                f"[Timezone] Invalid configured timezone '{name}', "
                f"falling back to server-local time: {e}"
            )
        return None


def now_in_timezone() -> datetime:
    """Return the current timezone-aware datetime in the configured or server-local zone."""
    zone = configured_timezone()
    if zone is not None:
        return datetime.now(UTC).astimezone(zone)
    return datetime.now().astimezone()
