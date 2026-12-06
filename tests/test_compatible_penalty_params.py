"""Penalty params are only sent when they carry a real value.

Some OpenAI-compatible endpoints (Gemini's among them) reject
``frequency_penalty`` / ``presence_penalty`` outright with HTTP 400. 0 is the
spec default, so omitting it changes nothing for providers that accept it.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import conf  # noqa: E402
from models.openai_compatible_bot import OpenAICompatibleBot  # noqa: E402


class _Bot(OpenAICompatibleBot):
    def __init__(self, frequency=0.0, presence=0.0):
        self._frequency = frequency
        self._presence = presence
        self.sent = None

    def get_api_config(self):
        return {
            "api_key": "k",
            "api_base": "https://example.com/v1",
            "model": "some-model",
            "default_temperature": 0.9,
            "default_top_p": 1.0,
            "default_frequency_penalty": self._frequency,
            "default_presence_penalty": self._presence,
        }

    def _handle_sync_response(self, request_params, api_key, api_base):
        self.sent = request_params
        return {}

    def _handle_stream_response(self, request_params, api_key, api_base):
        self.sent = request_params
        return iter(())


MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.mark.parametrize("stream", [False, True])
def test_default_penalties_are_not_sent(stream):
    bot = _Bot()
    bot.call_with_tools(MESSAGES, tools=None, stream=stream, model="some-model")

    assert "frequency_penalty" not in bot.sent
    assert "presence_penalty" not in bot.sent
    assert bot.sent["temperature"] == 0.9


def test_a_configured_penalty_is_still_sent():
    bot = _Bot(frequency=0.5, presence=-0.2)
    bot.call_with_tools(MESSAGES, tools=None, stream=False, model="some-model")

    assert bot.sent["frequency_penalty"] == 0.5
    assert bot.sent["presence_penalty"] == -0.2


def test_a_per_call_penalty_overrides_the_default():
    bot = _Bot()
    bot.call_with_tools(MESSAGES, tools=None, stream=False, model="some-model", frequency_penalty=0.3)

    assert bot.sent["frequency_penalty"] == 0.3
    assert "presence_penalty" not in bot.sent


def test_the_plain_chat_args_drop_default_penalties(monkeypatch):
    from models.chatgpt.chat_gpt_bot import ChatGPTBot

    monkeypatch.setitem(conf(), "model", "some-model")
    monkeypatch.setitem(conf(), "frequency_penalty", 0)
    monkeypatch.setitem(conf(), "presence_penalty", 0.4)
    bot = ChatGPTBot()

    assert "frequency_penalty" not in bot.args
    assert bot.args["presence_penalty"] == 0.4
