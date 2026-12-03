"""Regression coverage for DashScope prompt-cache accounting."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.mark.parametrize("mode", ["stream", "sync", "vision"])
@pytest.mark.parametrize("cache_usage, expected", [
    ({"prompt_tokens_details": {"cached_tokens": 1500}}, {"cached_tokens": 1500}),
    ({"cached_tokens": 1500}, {"cached_tokens": 1500}),
    ({"prompt_tokens_details": {"cached_tokens": 0}}, {"cached_tokens": 0}),
    ({}, None),
])
def test_dashscope_cached_usage(mode, cache_usage, expected):
    from agent.protocol.agent_stream import _cache_hit_tokens
    from models.dashscope.dashscope_bot import DashscopeBot

    bot = DashscopeBot.__new__(DashscopeBot)
    bot.model_name = "qwen-plus"
    response = SimpleNamespace(
        status_code=200,
        output={"choices": [{"message": {"content": "Hello"}, "finish_reason": "stop"}]},
        usage={"input_tokens": 2000, "output_tokens": 10, "total_tokens": 2010, **cache_usage},
    )
    messages = [{"role": "user", "content": "Hello"}]

    with patch("models.dashscope.dashscope_bot.conf", return_value={}):
        if mode == "vision":
            with patch("models.dashscope.dashscope_bot.MultiModalConversation") as multimodal:
                multimodal.call.return_value = response
                result = bot.call_vision("https://example.com/image.png", "Describe this image")
        else:
            stream = mode == "stream"
            # Patch the module's own reference: other tests may replace
            # sys.modules["dashscope"] with a stub that lacks Generation.call.
            with patch("models.dashscope.dashscope_bot.dashscope") as sdk:
                sdk.Generation.call.return_value = iter([response]) if stream else response
                result = bot.call_with_tools(messages, stream=stream)
                if stream:
                    result, = result

    usage = result["usage"]
    assert usage["prompt_tokens"] == 2000
    assert usage["completion_tokens"] == 10
    assert usage["total_tokens"] == 2010
    assert usage.get("prompt_tokens_details") == expected
    assert _cache_hit_tokens(usage) == (expected or {}).get("cached_tokens", 0)
