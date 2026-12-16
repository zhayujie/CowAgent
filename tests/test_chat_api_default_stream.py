# encoding:utf-8
"""The Chat API's default response mode is configurable for callers that cannot
add `stream` to their request body, and an explicit value in the request still
wins over it."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from channel.web.api import openai_compat
from channel.web.api.openai_compat import OpenAIAPIError

_MESSAGES = [{"role": "user", "content": "Summarize the workspace"}]


def _values(payload, config, monkeypatch):
    monkeypatch.setattr(openai_compat, "conf", lambda: config)
    return openai_compat._request_values(payload, "chatcmpl-default-stream")


def test_an_omitted_stream_follows_the_configured_default(monkeypatch):
    values = _values({"messages": _MESSAGES},
                     {"external_api_default_stream": True}, monkeypatch)
    assert values["stream"] is True


def test_the_default_stays_non_streaming_when_it_is_unset(monkeypatch):
    values = _values({"messages": _MESSAGES}, {}, monkeypatch)
    assert values["stream"] is False


def test_an_explicit_false_wins_over_a_streaming_default(monkeypatch):
    values = _values({"messages": _MESSAGES, "stream": False},
                     {"external_api_default_stream": True}, monkeypatch)
    assert values["stream"] is False


def test_an_explicit_true_wins_over_a_non_streaming_default(monkeypatch):
    values = _values({"messages": _MESSAGES, "stream": True}, {}, monkeypatch)
    assert values["stream"] is True


def test_a_non_boolean_stream_is_still_rejected(monkeypatch):
    with pytest.raises(OpenAIAPIError) as raised:
        _values({"messages": _MESSAGES, "stream": "yes"},
                {"external_api_default_stream": True}, monkeypatch)
    assert raised.value.status_code == 400
