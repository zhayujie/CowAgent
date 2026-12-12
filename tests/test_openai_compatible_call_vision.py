"""OpenAICompatibleBot.call_vision routes through _get_http_client() and LinkAIBot credentials."""

import json

import pytest
import requests

import config as config_module
from config import Config
from models.chatgpt.chat_gpt_bot import AzureChatGPTBot, ChatGPTBot
from models.linkai.link_ai_bot import LinkAIBot
from models.openai.open_ai_bot import OpenAIBot


_PROXY_ENV_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=None):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text is not None else json.dumps(payload or {})

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def _chat_ok(content="a cat", usage=None):
    return _FakeResponse(
        status_code=200,
        payload={
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": usage,
        },
    )


@pytest.fixture(autouse=True)
def _isolate_proxy_env(monkeypatch):
    for var in _PROXY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def _capture_posts(monkeypatch, response):
    captured = []

    def fake_post(url, headers=None, json=None, timeout=None, proxies=None, params=None, **extra):
        captured.append({
            "url": url,
            "headers": dict(headers or {}),
            "json": json,
            "timeout": timeout,
            "proxies": proxies,
            "params": params,
            "extra": extra,
        })
        return response

    monkeypatch.setattr(requests, "post", fake_post)
    return captured


def test_azure_call_vision_uses_deployment_url_api_key_and_version(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "chatGPTOnAzure",
            "open_ai_api_key": "az-secret-key",
            "open_ai_api_base": "https://my.openai.azure.com/",
            "azure_deployment_id": "dep1",
            "azure_api_version": "2024-02-01",
            "model": "gpt-4o",
            "proxy": "http://127.0.0.1:7890",
        }),
    )
    captured = _capture_posts(
        monkeypatch,
        _chat_ok("azure ok", {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}),
    )

    result = AzureChatGPTBot().call_vision("https://example.com/img.png", "describe")

    assert result == {
        "model": "gpt-4o",
        "content": "azure ok",
        "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
    }
    assert len(captured) == 1
    req = captured[0]
    assert req["url"] == "https://my.openai.azure.com/openai/deployments/dep1/chat/completions"
    assert req["params"] == {"api-version": "2024-02-01"}
    assert req["headers"]["api-key"] == "az-secret-key"
    assert "Authorization" not in req["headers"]
    assert req["proxies"] == {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}


def test_keyless_custom_provider_call_vision_omits_auth_and_keeps_headers_and_proxy(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "custom:local1",
            "proxy": "http://127.0.0.1:7890",
            "custom_providers": [{
                "id": "local1",
                "name": "Local Ollama",
                "api_key": "",
                "api_base": "http://localhost:11434/v1/",
                "model": "llava",
                "headers": {"X-Custom": "yes"},
            }],
        }),
    )
    captured = _capture_posts(monkeypatch, _chat_ok("local ok", {}))

    result = ChatGPTBot("custom:local1").call_vision("https://example.com/img.png", "what is this?")

    assert result["content"] == "local ok"
    assert result["model"] == "llava"
    assert len(captured) == 1
    req = captured[0]
    assert req["url"] == "http://localhost:11434/v1/chat/completions"
    assert "Authorization" not in req["headers"]
    assert req["headers"]["X-Custom"] == "yes"
    assert req["proxies"] == {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}


def test_keyed_custom_provider_call_vision_sends_bearer_and_custom_headers(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "custom:c2",
            "custom_providers": [{
                "id": "c2",
                "name": "Relay",
                "api_key": "sk-custom-1",
                "api_base": "https://relay.example.test/v1",
                "model": "gpt-4o",
                "headers": {"X-Tenant": "t1"},
            }],
        }),
    )
    captured = _capture_posts(monkeypatch, _chat_ok("relay ok", {}))

    result = ChatGPTBot("custom:c2").call_vision("https://example.com/img.png", "describe")

    assert result["content"] == "relay ok"
    req = captured[0]
    assert req["url"] == "https://relay.example.test/v1/chat/completions"
    assert req["headers"]["Authorization"] == "Bearer sk-custom-1"
    assert req["headers"]["X-Tenant"] == "t1"
    assert req["proxies"] is None


@pytest.mark.parametrize(
    "linkai_base,expected_url",
    [
        ("https://api.link-ai.tech", "https://api.link-ai.tech/v1/chat/completions"),
        ("https://api.link-ai.tech/v1", "https://api.link-ai.tech/v1/chat/completions"),
        ("", "https://api.link-ai.tech/v1/chat/completions"),
    ],
)
def test_linkai_call_vision_uses_linkai_credentials_and_host_headers(
    monkeypatch, linkai_base, expected_url
):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "linkai",
            "model": "deepseek-flash",
            "linkai_api_key": "Link_real_key",
            "linkai_api_base": linkai_base,
            "open_ai_api_key": "sk-wrong-openai",
            "open_ai_api_base": "https://api.openai.com/v1",
            "proxy": "http://127.0.0.1:8888",
        }),
    )
    captured = _capture_posts(monkeypatch, _chat_ok("linkai ok", {}))

    result = LinkAIBot().call_vision("https://example.com/img.png", "describe")

    assert result["content"] == "linkai ok"
    assert result["model"] == "deepseek-flash"
    req = captured[0]
    assert req["url"] == expected_url
    assert req["headers"]["Authorization"] == "Bearer Link_real_key"
    assert req["headers"]["X-Title"] == "CowAgent"
    assert req["proxies"] == {"http": "http://127.0.0.1:8888", "https": "http://127.0.0.1:8888"}


def test_call_vision_returns_error_dict_on_http_error(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "chatGPT",
            "open_ai_api_key": "sk-bad",
            "open_ai_api_base": "https://api.openai.com/v1",
            "model": "gpt-4o",
        }),
    )
    _capture_posts(
        monkeypatch,
        _FakeResponse(status_code=401, payload={"error": {"message": "invalid api key"}}),
    )

    result = ChatGPTBot("chatGPT").call_vision("https://example.com/img.png", "describe")

    assert result["error"] is True
    assert "HTTP 401" in result["message"]
    assert "invalid api key" in result["message"]


def test_call_vision_responses_mode_uses_default_base_when_unset(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "chatGPT",
            "open_ai_api_key": "sk-resp",
            "open_ai_api_base": "",
            "open_ai_api_type": "responses",
            "model": "gpt-5.4",
        }),
    )
    captured = _capture_posts(
        monkeypatch,
        _FakeResponse(
            status_code=200,
            payload={
                "id": "resp_1",
                "model": "gpt-5.4",
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "resp ok"}]}],
                "usage": {"input_tokens": 5, "output_tokens": 6, "total_tokens": 11},
            },
        ),
    )

    result = ChatGPTBot("chatGPT").call_vision("https://example.com/img.png", "describe")

    assert result == {
        "model": "gpt-5.4",
        "content": "resp ok",
        "usage": {"prompt_tokens": 5, "completion_tokens": 6, "total_tokens": 11},
    }
    assert captured[0]["url"] == "https://api.openai.com/v1/responses"
    assert captured[0]["headers"]["Authorization"] == "Bearer sk-resp"


def test_call_vision_handles_empty_model_and_null_content_or_usage(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "chatGPT",
            "open_ai_api_key": "sk-ok",
            "open_ai_api_base": "https://api.openai.com/v1",
            "model": "",
        }),
    )
    captured = _capture_posts(monkeypatch, _chat_ok(content=None, usage=None))

    result = ChatGPTBot("chatGPT").call_vision("https://example.com/img.png", "describe")

    assert result == {
        "model": "gpt-4o",
        "content": "",
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
    assert captured[0]["json"]["model"] == "gpt-4o"


@pytest.mark.parametrize("api_base", [None, "", "   "])
def test_custom_provider_without_api_base_does_not_leak_headers_to_openai(monkeypatch, api_base):
    entry = {
        "id": "x",
        "model": "gpt-4o",
        "headers": {"X-Api-Key": "provider-secret"},
    }
    if api_base is not None:
        entry["api_base"] = api_base
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "custom:x",
            "model": "gpt-4o",
            "custom_providers": [entry],
        }),
    )
    captured = _capture_posts(monkeypatch, _chat_ok("should not send", {}))

    result = ChatGPTBot("custom:x").call_vision("https://example.com/img.png", "describe")

    assert result["error"] is True
    assert "api_base" in result["message"]
    assert captured == []


@pytest.mark.parametrize("bot_factory", [lambda: ChatGPTBot("chatGPT"), OpenAIBot])
def test_openai_reconf_clearing_api_base_does_not_send_new_key_to_stale_relay(
    monkeypatch, bot_factory
):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "chatGPT",
            "open_ai_api_key": "sk-old",
            "open_ai_api_base": "https://relay.example.test/v1",
            "model": "gpt-4o",
        }),
    )
    bot = bot_factory()

    # Simulate reconf / load_config clearing the relay and rotating to a new OpenAI key.
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "chatGPT",
            "open_ai_api_key": "sk-new-official",
            "open_ai_api_base": "",
            "model": "gpt-4o",
        }),
    )
    captured = _capture_posts(monkeypatch, _chat_ok("official ok", {}))

    result = bot.call_vision("https://example.com/img.png", "describe")

    assert result["content"] == "official ok"
    assert len(captured) == 1
    assert captured[0]["url"] == "https://api.openai.com/v1/chat/completions"
    assert captured[0]["headers"]["Authorization"] == "Bearer sk-new-official"


def test_custom_provider_reconf_drops_stale_auth_headers_for_new_endpoint(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "custom:c1",
            "custom_providers": [{
                "id": "c1",
                "api_key": "",
                "api_base": "https://a.example.test/v1",
                "model": "gpt-4o",
                "headers": {"X-Api-Key": "secret-a"},
            }],
        }),
    )
    bot = ChatGPTBot("custom:c1")

    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "custom:c1",
            "custom_providers": [{
                "id": "c1",
                "api_key": "",
                "api_base": "https://b.example.test/v1",
                "model": "gpt-4o",
            }],
        }),
    )
    captured = _capture_posts(monkeypatch, _chat_ok("b ok", {}))

    result = bot.call_vision("https://example.com/img.png", "describe")

    assert result["content"] == "b ok"
    assert len(captured) == 1
    assert captured[0]["url"] == "https://b.example.test/v1/chat/completions"
    assert "X-Api-Key" not in captured[0]["headers"]


def test_call_vision_truncates_oversized_http_error_message(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "config",
        Config({
            "bot_type": "chatGPT",
            "open_ai_api_key": "sk-ok",
            "open_ai_api_base": "https://api.openai.com/v1",
            "model": "gpt-4o",
        }),
    )
    huge_msg = "x" * 10000
    _capture_posts(
        monkeypatch,
        _FakeResponse(status_code=400, payload={"error": {"message": huge_msg}}),
    )

    result = ChatGPTBot("chatGPT").call_vision("https://example.com/img.png", "describe")

    assert result["error"] is True
    assert result["message"] == f"HTTP 400: {'x' * 500}"
