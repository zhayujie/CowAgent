# encoding:utf-8
"""Error-handling tests for AzureChatGPTBot.create_img (dall-e-3)."""
import os
import sys
from unittest.mock import MagicMock

import pytest
import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config as config_module
from config import Config


def _configure_azure_dalle3(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config(
            {
                "bot_type": "azure",
                "text_to_image": "dall-e-3",
                "azure_openai_dalle_api_base": "https://res.openai.azure.com",
                "azure_openai_dalle_api_key": "azure-key",
            }
        ),
    )


@pytest.mark.parametrize(
    "exc",
    [
        requests.exceptions.Timeout("request timed out"),
        requests.exceptions.ConnectionError("connection refused"),
    ],
)
def test_create_img_handles_request_exception_without_response(monkeypatch, exc):
    _configure_azure_dalle3(monkeypatch)
    monkeypatch.setattr(
        "models.chatgpt.chat_gpt_bot.requests.post",
        MagicMock(side_effect=exc),
    )
    from models.chatgpt.chat_gpt_bot import AzureChatGPTBot

    ok, msg = AzureChatGPTBot.__new__(AzureChatGPTBot).create_img("a cat")
    assert ok is False
    assert str(exc) in msg


@pytest.mark.parametrize(
    "payload, expected",
    [
        ({"error": {"message": "Content policy violation"}}, "Content policy violation"),
        ({"error": "rate limit exceeded"}, "rate limit exceeded"),
        ({"error": None}, "500 Server Error"),
        (["unexpected list"], "500 Server Error"),
    ],
)
def test_create_img_handles_varied_error_json_shapes(monkeypatch, payload, expected):
    _configure_azure_dalle3(monkeypatch)
    response = MagicMock()
    response.raise_for_status.side_effect = requests.exceptions.HTTPError(
        "500 Server Error", response=response
    )
    response.json.return_value = payload
    monkeypatch.setattr(
        "models.chatgpt.chat_gpt_bot.requests.post",
        MagicMock(return_value=response),
    )
    from models.chatgpt.chat_gpt_bot import AzureChatGPTBot

    ok, msg = AzureChatGPTBot.__new__(AzureChatGPTBot).create_img("a cat")
    assert ok is False
    assert expected in msg


def test_create_img_handles_non_json_http_error(monkeypatch):
    _configure_azure_dalle3(monkeypatch)
    response = MagicMock()
    response.raise_for_status.side_effect = requests.exceptions.HTTPError(
        "502 Bad Gateway", response=response
    )
    response.json.side_effect = ValueError("No JSON")
    monkeypatch.setattr(
        "models.chatgpt.chat_gpt_bot.requests.post",
        MagicMock(return_value=response),
    )
    from models.chatgpt.chat_gpt_bot import AzureChatGPTBot

    ok, msg = AzureChatGPTBot.__new__(AzureChatGPTBot).create_img("a cat")
    assert ok is False
    assert "502 Bad Gateway" in msg
