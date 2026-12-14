"""Stream idle budgets must be configurable, not fixed in source.

A long-running turn can legitimately stay quiet (waiting on a slow subagent),
but the web console closed such a stream after 10 minutes and the
OpenAI-compatible endpoint after 10 minutes, both hard-coded.  Both budgets now
come from config while keeping the old values as defaults.
"""

from unittest.mock import patch

from channel.web.api import openai_compat as oc
from channel.web.core import channel as channel_mod
from channel.web.core.channel import _sse_idle_timeout_seconds

WebChannel = dict(zip(
    channel_mod.WebChannel.__code__.co_freevars,
    (cell.cell_contents for cell in channel_mod.WebChannel.__closure__),
))["cls"]


def test_sse_idle_timeout_defaults_to_1800():
    with patch("config.conf", return_value={}):
        assert _sse_idle_timeout_seconds() == 1800.0


def test_sse_idle_timeout_reads_config():
    with patch("config.conf", return_value={"web_sse_idle_timeout": 604800}):
        assert _sse_idle_timeout_seconds() == 604800.0


def test_sse_idle_timeout_ignores_invalid_values():
    for bad in (0, -5, "oops"):
        with patch("config.conf", return_value={"web_sse_idle_timeout": bad}):
            assert _sse_idle_timeout_seconds() == 1800.0


def test_stream_response_uses_the_class_budget_not_a_hardcoded_600():
    # The class attribute is what stream_response reads; it must derive from
    # the configurable helper rather than the old literal.
    assert WebChannel.SSE_IDLE_TIMEOUT_SECONDS == _sse_idle_timeout_seconds()


def test_openai_compat_idle_timeout_defaults_to_600():
    with patch("config.conf", return_value={}):
        assert oc._stream_idle_seconds() == 600.0


def test_openai_compat_idle_timeout_reads_config():
    raw = {"openai_compat": {"stream_idle_timeout": 604800}}
    with patch("config.conf", return_value=raw):
        assert oc._stream_idle_seconds() == 604800.0


def test_openai_compat_idle_timeout_ignores_invalid_values():
    for bad in (0, -5, "oops"):
        raw = {"openai_compat": {"stream_idle_timeout": bad}}
        with patch("config.conf", return_value=raw):
            assert oc._stream_idle_seconds() == 600.0
