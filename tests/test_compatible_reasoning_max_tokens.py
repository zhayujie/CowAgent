"""GPT-5.x / o-series models get the token cap as ``max_completion_tokens``.

OpenAI's reasoning models reject ``max_tokens`` on /v1/chat/completions with
HTTP 400 ("Use 'max_completion_tokens' instead"), and the agent always passes a
``max_tokens`` value taken from the model catalog.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.openai_compatible_bot import OpenAICompatibleBot  # noqa: E402


class _Bot(OpenAICompatibleBot):
    def __init__(self):
        self.sent = None

    def get_api_config(self):
        return {"api_key": "k", "api_base": "https://example.com/v1", "model": "some-model"}

    def _handle_sync_response(self, request_params, api_key, api_base):
        self.sent = request_params
        return {}

    def _handle_stream_response(self, request_params, api_key, api_base):
        self.sent = request_params
        return iter(())


MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.mark.parametrize("model", ["gpt-5.4", "gpt-5-mini", "o3", "o4-mini"])
@pytest.mark.parametrize("stream", [False, True])
def test_reasoning_models_send_max_completion_tokens(model, stream):
    bot = _Bot()
    bot.call_with_tools(MESSAGES, tools=None, stream=stream, model=model, max_tokens=4096)

    assert "max_tokens" not in bot.sent
    assert bot.sent["max_completion_tokens"] == 4096


def test_other_models_keep_max_tokens():
    bot = _Bot()
    bot.call_with_tools(MESSAGES, tools=None, stream=False, model="some-model", max_tokens=4096)

    assert bot.sent["max_tokens"] == 4096
    assert "max_completion_tokens" not in bot.sent
