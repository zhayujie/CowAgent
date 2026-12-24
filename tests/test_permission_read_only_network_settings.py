# encoding:utf-8
"""Read-only may list interfaces, addresses and routes, not change them."""

import pytest

from agent.permission.policy import READ_ONLY, check_tool_call


def _read_only(command):
    return check_tool_call(READ_ONLY, "bash", {"command": command})


CHANGING_FORMS = [
    "ip link set eth0 down",
    "ip addr add 10.0.0.2/24 dev eth0",
    "ip a a 10.0.0.2/24 dev eth0",
    "ip route del default",
    "ip route flush cache",
    "ip -4 addr flush dev eth0",
    "ip -n blue link set lo up",
    "ip netns exec blue rm -rf /tmp/x",
    "ip netns add blue",
    "ip -batch cmds.txt",
    "ip -b cmds.txt",
    "ifconfig eth0 down",
    "ifconfig eth0 10.0.0.2 netmask 255.255.255.0",
    "ifconfig -a && ip link set eth0 down",
]


@pytest.mark.parametrize("command", CHANGING_FORMS)
def test_read_only_refuses_changing_network_settings(command):
    decision = _read_only(command)
    assert not decision.allowed, f"{command!r} was allowed"


READING_FORMS = [
    "ip addr",
    "ip a",
    "ip -br a",
    "ip -4 addr show dev eth0",
    "ip -s -s link",
    "ip -j route",
    "ip route show table all",
    "ip route get 1.1.1.1",
    "ip -n blue addr",
    "ip netns",
    "ip netns list",
    "ip neigh show",
    "ip monitor",
    "ifconfig",
    "ifconfig -a",
    "ifconfig eth0",
    "ip addr | grep inet",
]


@pytest.mark.parametrize("command", READING_FORMS)
def test_read_only_still_allows_reading_network_state(command):
    assert _read_only(command).allowed, command
