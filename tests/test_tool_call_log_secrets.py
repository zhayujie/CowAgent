"""The agent loop logs every tool call with its arguments.

``env_config(action=set, value=...)`` carries a credential the user just
handed over, so the line written to run.log must not contain it. Matching
known secrets cannot help here: the value is new until the call has run.
"""

from agent.protocol.agent_stream import format_tool_calls_for_log
from agent.tools.env_config.env_config import EnvConfig


def test_a_secret_argument_is_left_out_of_the_log_line():
    calls = [{"name": "env_config", "arguments": {"action": "set", "key": "API_TOKEN", "value": "tok-live-123456"}}]

    line = format_tool_calls_for_log(calls, {"env_config": EnvConfig(config={})})

    assert "tok-live-123456" not in line
    assert line == "env_config(action=set, key=API_TOKEN, value=***)"


def test_other_tools_keep_their_arguments_and_long_values_are_cut():
    calls = [
        {"name": "bash", "arguments": {"command": "x" * 300}},
        {"name": "time", "arguments": {}},
        {"name": "unknown", "arguments": "raw"},
    ]

    line = format_tool_calls_for_log(calls, {})

    assert line == f"bash(command={'x' * 200}...(300 chars)), time, unknown"
