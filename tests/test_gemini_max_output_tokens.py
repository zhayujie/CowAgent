"""Gemini must send the configured output cap, like every other bot does.

The agent resolves a model's catalogued ``max_output_tokens`` and hands it to
the bot as ``max_tokens`` (``bridge/agent_bridge.py`` only adds the kwarg when
it is set, "the actual completion cap sent to the provider is handled
separately by the bot"). ``GoogleGeminiBot.call_with_tools`` built its
``generationConfig`` from ``temperature`` and the thinking level only, so the
cap was dropped and every agent call ran on Google's default output budget.
``call_vision`` in the same file and ``openai_compatible_bot`` both send it.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import conf  # noqa: E402
from models.gemini import google_gemini_bot  # noqa: E402
from models.gemini.google_gemini_bot import GoogleGeminiBot  # noqa: E402

MESSAGES = [{"role": "user", "content": "hi"}]


class _FakeResponse:
    status_code = 200
    text = ""

    def json(self):
        return {
            "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
        }

    def close(self):
        pass


def _bot(monkeypatch):
    monkeypatch.setitem(conf(), "gemini_api_key", "test-key")
    monkeypatch.setitem(conf(), "gemini_api_base", "https://gemini.example.com")
    monkeypatch.setitem(conf(), "model", "gemini-2.5-flash")
    return GoogleGeminiBot.__new__(GoogleGeminiBot)


def _call(monkeypatch, stream=False, **kwargs):
    """Run call_with_tools offline and return the JSON body it would post."""
    posted = {}

    def fake_post(url, headers=None, json=None, **extra):
        posted["url"] = url
        posted["payload"] = json
        return _FakeResponse()

    monkeypatch.setattr(google_gemini_bot.requests, "post", fake_post)
    GoogleGeminiBot.call_with_tools(_bot(monkeypatch), MESSAGES, tools=None,
                                    stream=stream, **kwargs)
    return posted["payload"]


def test_the_catalogued_cap_is_sent_as_max_output_tokens(monkeypatch):
    payload = _call(monkeypatch, max_tokens=1234)

    assert payload["generationConfig"]["maxOutputTokens"] == 1234


def test_the_cap_survives_alongside_the_other_generation_settings(monkeypatch):
    payload = _call(monkeypatch, max_tokens=4096, temperature=0.3)

    config = payload["generationConfig"]
    assert config["maxOutputTokens"] == 4096
    assert config["temperature"] == 0.3


def test_no_cap_is_sent_when_none_was_configured(monkeypatch):
    # A model without a catalogued max_output_tokens must not grow an explicit
    # one: some gateways reject it.
    payload = _call(monkeypatch, temperature=0.3)

    config = payload.get("generationConfig", {})
    assert "maxOutputTokens" not in config
    assert config["temperature"] == 0.3


def test_the_cap_is_sent_on_the_streaming_path_too(monkeypatch):
    # The agent loop streams; both modes build the same payload, but only this
    # one is on the hot path.
    payload = _call(monkeypatch, stream=True, max_tokens=2048)

    assert payload["generationConfig"]["maxOutputTokens"] == 2048


@pytest.mark.parametrize("value", [256, 8192])
def test_the_value_is_passed_through_unchanged(monkeypatch, value):
    payload = _call(monkeypatch, max_tokens=value)

    assert payload["generationConfig"]["maxOutputTokens"] == value
