"""An interval schedule must be described with every unit it has.

The description floored the interval to its largest unit, so a task stored as
every 5400 seconds was reported as "every 1 hour" in the create, update, list
and get replies. The model relays that text to the user, while the web console
shows the same task as 1h 30m.
"""

from agent.tools.scheduler.scheduler_tool import SchedulerTool


def _describe(seconds):
    return SchedulerTool()._format_schedule_description(
        {"type": "interval", "seconds": seconds}
    )


def test_interval_with_a_remainder_names_every_unit():
    assert _describe(5400) == "每 1 小时 30 分钟"
    assert _describe(90) == "每 1 分钟 30 秒"
    assert _describe(90000) == "每 1 天 1 小时"
    assert _describe(3661) == "每 1 小时 1 分钟 1 秒"


def test_whole_unit_intervals_keep_their_wording():
    assert _describe(86400) == "每 1 天"
    assert _describe(2 * 86400) == "每 2 天"
    assert _describe(3600) == "每 1 小时"
    assert _describe(1800) == "每 30 分钟"
    assert _describe(45) == "每 45 秒"
