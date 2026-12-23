"""call_vision must survive a 200 response whose ``usage`` is JSON null.

OpenAI-compatible proxies/gateways may return ``"usage": null``. ``dict.get``
only defaults when the key is absent, so ``data.get("usage", {})`` yields
``None`` and ``usage.get(...)`` raises AttributeError, discarding the parsed
content. The parsed content with zeroed usage counts must be returned instead.
"""
from unittest.mock import MagicMock

from common import const
from models.deepseek import deepseek_bot
from models.doubao import doubao_bot
from models.mimo import mimo_bot
from models.minimax import minimax_bot
from models.moonshot import moonshot_bot


def _fake_post(monkeypatch, module, payload):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = payload
    response.text = ""
    monkeypatch.setattr(module.requests, "post", lambda *args, **kwargs: response)


def _payload(usage):
    return {"choices": [{"message": {"content": "A cat"}}], "usage": usage}


def _assert_zeroed(result, model):
    assert result == {
        "model": model,
        "content": "A cat",
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def test_doubao_call_vision_null_usage(monkeypatch):
    monkeypatch.setattr(doubao_bot, "conf", lambda: {
        "model": "doubao-test", "ark_api_key": "k",
        "ark_base_url": "https://ark.example/v3",
    })
    _fake_post(monkeypatch, doubao_bot, _payload(None))
    bot = doubao_bot.DoubaoBot.__new__(doubao_bot.DoubaoBot)
    bot.args = {"model": "doubao-test"}

    _assert_zeroed(bot.call_vision("https://example.com/img.png", "describe"), "doubao-test")


def test_moonshot_call_vision_null_usage(monkeypatch):
    monkeypatch.setattr(moonshot_bot, "conf", lambda: {
        "model": "kimi-k2.6", "moonshot_api_key": "k",
        "moonshot_base_url": "https://api.moonshot.cn/v1",
    })
    _fake_post(monkeypatch, moonshot_bot, _payload(None))
    bot = moonshot_bot.MoonshotBot.__new__(moonshot_bot.MoonshotBot)
    bot.args = {"model": "kimi-k2.6"}

    _assert_zeroed(bot.call_vision("https://example.com/img.png", "describe"), "kimi-k2.6")


def test_minimax_call_vision_null_usage(monkeypatch):
    monkeypatch.setattr(minimax_bot, "conf", lambda: {
        "model": const.MINIMAX_M3_1_FLASH, "minimax_api_key": "k",
        "minimax_api_base": "https://api.minimaxi.com/v1",
    })
    _fake_post(monkeypatch, minimax_bot, _payload(None))
    bot = minimax_bot.MinimaxBot.__new__(minimax_bot.MinimaxBot)
    bot.args = {"model": const.MINIMAX_M3_1_FLASH}

    _assert_zeroed(
        bot.call_vision("https://example.com/img.png", "describe"),
        const.MINIMAX_M3_1_FLASH,
    )


def test_mimo_call_vision_null_usage(monkeypatch):
    monkeypatch.setattr(mimo_bot, "conf", lambda: {
        "model": const.MIMO_V2_6_PRO, "mimo_api_key": "k",
        "mimo_api_base": "https://api.xiaomimimo.com/v1",
    })
    _fake_post(monkeypatch, mimo_bot, _payload(None))
    bot = mimo_bot.MimoBot.__new__(mimo_bot.MimoBot)
    bot.args = {"model": const.MIMO_V2_6_PRO}

    _assert_zeroed(bot.call_vision("https://example.com/img.png", "describe"), const.MIMO_V2_6_PRO)


def test_deepseek_call_vision_null_usage(monkeypatch):
    monkeypatch.setattr(deepseek_bot, "conf", lambda: {
        "model": const.DEEPSEEK_FLASH, "deepseek_api_key": "k",
        "deepseek_api_base": "https://api.deepseek.com/v1",
    })
    _fake_post(monkeypatch, deepseek_bot, _payload(None))
    bot = deepseek_bot.DeepSeekBot.__new__(deepseek_bot.DeepSeekBot)
    bot.args = {"model": const.DEEPSEEK_FLASH}

    _assert_zeroed(bot.call_vision("https://example.com/img.png", "describe"), const.DEEPSEEK_FLASH)


def test_doubao_call_vision_real_usage_still_used(monkeypatch):
    monkeypatch.setattr(doubao_bot, "conf", lambda: {
        "model": "doubao-test", "ark_api_key": "k",
        "ark_base_url": "https://ark.example/v3",
    })
    _fake_post(monkeypatch, doubao_bot, _payload(
        {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}))
    bot = doubao_bot.DoubaoBot.__new__(doubao_bot.DoubaoBot)
    bot.args = {"model": "doubao-test"}

    assert bot.call_vision("https://example.com/img.png", "describe")["usage"] == {
        "prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18,
    }
