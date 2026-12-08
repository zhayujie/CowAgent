"""Shared IANA timezone helpers for memory, prompts, time tools, and scheduler.

When an explicit IANA timezone (or ``timezone`` in ``config.json``) is configured,
wall-clock dates and times are computed with full IANA/DST rules via ``zoneinfo``.
When unset, helpers fall back to the server-local aware timezone so existing
deployments keep their legacy behavior.
"""

from datetime import datetime, timezone, tzinfo
from typing import Optional, Union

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


def resolve_user_timezone(
    tz: Optional[Union[str, tzinfo]] = None,
) -> Optional[tzinfo]:
    """Resolve an explicit or configured timezone; None means server-local.

    An explicit invalid timezone raises ValueError / ZoneInfoNotFoundError so
    callers fail fast. An invalid ambient config value logs a warning and falls
    back to server-local time so a typo in config.json does not break memory
    writes or prompt building.
    """
    if tz is not None:
        if isinstance(tz, tzinfo):
            return tz
        if isinstance(tz, str) and not tz.strip():
            tz = None
        else:
            return resolve_timezone(tz)

    configured = get_configured_timezone_name()
    if configured:
        try:
            return resolve_timezone(configured)
        except Exception as e:
            logger.warning(
                f"[Timezone] Invalid configured timezone '{configured}', "
                f"falling back to server-local time: {e}"
            )
    return None


def format_utc_offset(dt: datetime) -> str:
    """Format an aware datetime's UTC offset as ``UTC±HH`` or ``UTC±HH:MM``."""
    utcoffset = dt.utcoffset()
    offset = int(utcoffset.total_seconds()) if utcoffset is not None else 0
    sign = "+" if offset >= 0 else "-"
    hours, minutes = divmod(abs(offset) // 60, 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}" if minutes else f"UTC{sign}{hours:02d}"


def now_in_timezone(
    tz: Optional[Union[str, tzinfo]] = None,
    now: Optional[datetime] = None,
) -> datetime:
    """Return a timezone-aware current (or converted) datetime in *tz*.

    Precedence: explicit *tz* -> configured ``timezone`` -> server-local zone.
    """
    zone = resolve_user_timezone(tz)
    if now is None:
        if zone is not None:
            return datetime.now(UTC).astimezone(zone)
        return datetime.now().astimezone()

    is_aware = now.tzinfo is not None and now.tzinfo.utcoffset(now) is not None
    aware = now if is_aware else now.astimezone()
    if zone is not None:
        return aware.astimezone(zone)
    return aware.astimezone()
