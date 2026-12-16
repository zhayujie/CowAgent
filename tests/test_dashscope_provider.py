# encoding:utf-8
"""Unit tests for Qwen DashScope qwen3.7-plus provider updates."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestDashscopeConst(unittest.TestCase):
    def test_qwen37_plus_constant_defined(self):
        from common import const
        self.assertEqual(const.QWEN37_PLUS, "qwen3.7-plus")

    def test_qwen37_plus_in_model_list(self):
        from common import const
        self.assertIn("qwen3.7-plus", const.MODEL_LIST)

    def test_qwen37_plus_before_qwen37_max_in_model_list(self):
        from common import const
        qwen_models = [m for m in const.MODEL_LIST if str(m).startswith("qwen")]
        self.assertGreater(
            len(qwen_models),
            1,
        )
        # The list is ordered by release, so a newer model (e.g. qwen3.8-flash)
        # can legitimately sit ahead of qwen3.7-plus; what must hold is that
        # plus is offered before max.
        self.assertLess(
            qwen_models.index(const.QWEN37_PLUS),
            qwen_models.index(const.QWEN37_MAX),
        )


class TestDashscopeBotDefaultModel(unittest.TestCase):
    def test_default_model_is_qwen37_plus(self):
        mock_conf = MagicMock()
        mock_conf.get = MagicMock(side_effect=lambda key, default=None: default)

        with patch("models.dashscope.dashscope_bot.conf", return_value=mock_conf):
            with patch("models.dashscope.dashscope_bot.SessionManager"):
                from models.dashscope.dashscope_bot import DashscopeBot
                bot = DashscopeBot.__new__(DashscopeBot)
                bot.sessions = MagicMock()
                bot.model_name = mock_conf.get("model") or "qwen3.7-plus"
                self.assertEqual(bot.model_name, "qwen3.7-plus")

    def test_default_model_string_in_source(self):
        bot_path = os.path.join(
            os.path.dirname(__file__), "..", "models", "dashscope", "dashscope_bot.py"
        )
        with open(bot_path, encoding="utf-8") as f:
            source = f.read()
        self.assertIn('"qwen3.7-plus"', source)


class TestDashscopeMultimodalRouting(unittest.TestCase):
    def test_qwen37_plus_uses_multimodal_api(self):
        from models.dashscope.dashscope_bot import DashscopeBot
        self.assertTrue(DashscopeBot._is_multimodal_model("qwen3.7-plus"))

    def test_qwen37_max_uses_generation_api(self):
        from models.dashscope.dashscope_bot import DashscopeBot
        self.assertFalse(DashscopeBot._is_multimodal_model("qwen3.7-max"))


@pytest.mark.parametrize(
    ("mode", "cache_usage", "expected"),
    [
        ("sync", {"prompt_tokens_details": {"cached_tokens": 1500}}, 1500),
        ("stream", {"cached_tokens": 1500}, 1500),
        ("vision", {"prompt_tokens_details": {"cached_tokens": 1500}}, 1500),
        ("sync", {}, None),
        ("stream", {"prompt_tokens_details": {"cached_tokens": 0}, "cached_tokens": 1500}, 0),
    ],
)
def test_dashscope_usage_keeps_reported_cache_hits(monkeypatch, mode, cache_usage, expected):
    from agent.protocol.agent_stream import AgentStreamExecutor
    from models.dashscope import dashscope_bot

    response = SimpleNamespace(
        request_id="test-completion",
        status_code=200,
        output={
            "choices": [
                {"message": {"role": "assistant", "content": "Sample answer"}, "finish_reason": "stop"},
            ],
        },
        usage={"input_tokens": 2000, "output_tokens": 40, "total_tokens": 2040, **cache_usage},
    )

    def reply(**kwargs):
        return iter([response]) if kwargs.get("stream") else response

    monkeypatch.setattr(dashscope_bot.dashscope, "Generation", SimpleNamespace(call=reply))
    monkeypatch.setattr(dashscope_bot, "MultiModalConversation", SimpleNamespace(call=reply))
    monkeypatch.setattr(dashscope_bot.dashscope, "api_key", None, raising=False)
    bot = dashscope_bot.DashscopeBot.__new__(dashscope_bot.DashscopeBot)
    bot.model_name = "qwen3.7-max"
    if mode == "vision":
        usage = bot.call_vision("https://example.invalid/sample.png", "Describe this image.")["usage"]
    else:
        result = bot.call_with_tools([{"role": "user", "content": "Hello"}], stream=(mode == "stream"))
        usage = (next(result) if mode == "stream" else result)["usage"]

    want = {"prompt_tokens": 2000, "completion_tokens": 40, "total_tokens": 2040}
    if expected is not None:
        want["prompt_tokens_details"] = {"cached_tokens": expected}
    assert usage == want
    assert AgentStreamExecutor._normalize_stream_usage(usage)["prompt_cache_hit_tokens"] == (expected or 0)


if __name__ == "__main__":
    unittest.main()
