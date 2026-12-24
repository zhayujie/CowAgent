# encoding:utf-8
"""Read-only may inspect the clock, host name and kernel parameters, not change them."""

import pytest

from agent.permission.policy import READ_ONLY, check_tool_call


def _read_only(command, shell=None):
    return check_tool_call(READ_ONLY, "bash", {"command": command}, shell=shell)


SETTING_FORMS = [
    "date -s '2020-01-01 00:00'",
    "date --set=2020-01-01",
    "date --set 2020-01-01",
    "date -us 2020-01-01",
    "date 010100002020",
    "date -u 010100002020",
    "date -ud yesterday 010100002020",
    "date -f %Y 2020",
    "hostname newname",
    "hostname -F /etc/hostname",
    "hostname --file /etc/hostname",
    "hostname -b",
    "sysctl -w vm.swappiness=10",
    "sysctl vm.swappiness=10",
    "sysctl -p",
    "sysctl -p /etc/sysctl.d/99-x.conf",
    "sysctl --load=/etc/sysctl.conf",
    "sysctl --system",
    "sysctl -f /etc/sysctl.conf",
    "date -s 2020-01-01 && echo done",
]


@pytest.mark.parametrize("command", SETTING_FORMS)
def test_read_only_refuses_changing_a_system_setting(command):
    decision = _read_only(command)
    assert not decision.allowed, f"{command!r} was allowed"
    assert command.split()[0] in decision.reason


READING_FORMS = [
    "date",
    "date -u",
    "date +%s",
    "date '+%Y-%m-%d %H:%M'",
    "date -u +%Y-%m-%dT%H:%M:%SZ",
    "date -d yesterday +%F",
    "date -dsunday +%F",
    "date --date='2 days ago' +%F",
    "date -r README.md",
    "date -ud @1700000000 +%F",
    "date -ur 1700000000 +%F",
    "date -v 1d +%F",
    "date -v+1s +%s",
    "date --rfc-3339 seconds",
    "date --iso-8601=seconds",
    "date -Iseconds",
    "date -R",
    "date +%s 2>/dev/null",
    "date -j -f %Y%m%d 20200101 +%s",
    "hostname",
    "hostname -f",
    "hostname -I",
    "hostname --fqdn",
    "sysctl -a",
    "sysctl vm.swappiness",
    "sysctl -n kern.ostype",
    "sysctl -a | grep swappiness",
]


@pytest.mark.parametrize("command", READING_FORMS)
def test_read_only_still_allows_reading_system_state(command):
    assert _read_only(command).allowed, command


@pytest.mark.parametrize("command, shell", [
    ("date /t", "cmd"),
    ("hostname", "cmd"),
    ("date -Format yyyy-MM-dd", "pwsh"),
])
def test_windows_shells_keep_their_own_date_and_hostname(command, shell):
    assert _read_only(command, shell=shell).allowed, command
