"""A scheduled task's rule and next run, worded for the user in the UI language."""

from common import i18n


def schedule_text(schedule) -> str:
    schedule = schedule if isinstance(schedule, dict) else {}
    kind = schedule.get("type")
    if kind == "cron":
        return "cron {}".format(schedule.get("expression") or "?")
    if kind == "interval":
        return i18n.t("每 {}", "every {}").format(_interval(schedule.get("seconds") or 0))
    if kind == "once":
        run_at = _local(schedule.get("run_at"), schedule)
        return i18n.t("一次性 {}", "once at {}").format(run_at).strip() if run_at else i18n.t("一次性", "once")
    return i18n.t("未知规则", "unknown schedule")


def next_run_text(task: dict) -> str:
    return _local(task.get("next_run_at"), task.get("schedule")) or "-"


def _interval(seconds) -> str:
    try:
        remaining = int(seconds)
    except (TypeError, ValueError):
        return "?"
    parts = []
    for size, zh, en in ((86400, "天", "d"), (3600, "小时", "h"), (60, "分钟", "m"), (1, "秒", "s")):
        amount, remaining = divmod(remaining, size)
        if amount:
            parts.append(i18n.t(f"{amount} {zh}", f"{amount}{en}"))
    return " ".join(parts) or i18n.t("0 秒", "0s")


def _local(value, schedule) -> str:
    if not value:
        return ""
    try:
        from agent.tools.scheduler.time_utils import display_local, resolve_timezone
        from common.timezone import configured_timezone

        name = (schedule or {}).get("timezone") if isinstance(schedule, dict) else None
        zone = resolve_timezone(name) if name else configured_timezone()
        return display_local(value, zone).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(value).replace("T", " ")[:16]
