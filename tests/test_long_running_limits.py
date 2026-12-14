"""Long-running jobs must not be cut off by hard-coded hour/minute ceilings.

Delegation and subagent budgets are already config keys, but a 3600s validation
cap rejected any larger value.  The subagent concurrency ceiling and the bash
foreground timeout ceiling were likewise fixed in source, so raising them
needed a patch that a future upgrade would wipe.
"""

from unittest.mock import patch

import pytest

from agent.subagent.runner import SubagentSettings
from agent.tools.agent_delegate.agent_delegate import DelegationPolicy
from agent.tools.bash import bash as bash_mod


def test_delegation_accepts_a_multi_day_budget():
    policy = DelegationPolicy.from_config({"timeout_seconds": 604800})

    assert policy.timeout_seconds == 604800.0


def test_delegation_still_rejects_non_positive_budgets():
    for bad in (0, -1):
        with pytest.raises(ValueError):
            DelegationPolicy.from_config({"timeout_seconds": bad})


def test_delegation_default_is_unchanged():
    assert DelegationPolicy.from_config({}).timeout_seconds == 600.0


def test_subagent_accepts_a_multi_day_budget_and_higher_concurrency():
    raw = {"subagent": {"max_concurrent": 30, "timeout_seconds": 604800}}
    with patch("config.conf", return_value=raw):
        settings = SubagentSettings.from_config()

    assert settings.max_concurrent == 30
    assert settings.timeout_seconds == 604800.0


def test_bash_max_timeout_reads_tools_bash_config():
    with patch("config.conf", return_value={"tools": {"bash": {"max_timeout": 21600}}}):
        assert bash_mod._max_timeout_from_config() == 21600


def test_bash_max_timeout_accepts_a_top_level_bash_section():
    with patch("config.conf", return_value={"bash": {"max_timeout": 7200}}):
        assert bash_mod._max_timeout_from_config() == 7200


def test_bash_max_timeout_defaults_to_six_hundred():
    with patch("config.conf", return_value={}):
        assert bash_mod._max_timeout_from_config() == 600
