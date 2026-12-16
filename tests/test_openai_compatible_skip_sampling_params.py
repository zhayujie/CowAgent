# encoding:utf-8
"""A custom provider can opt out of the sampling parameters, so a model that
accepts one fixed value can be used through an OpenAI-compatible endpoint.
The option lives on the provider entry, not on the global config: one gateway
or one model needing it must not change every other bot's request."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from models import custom_provider
from models.openai_compatible_bot import OpenAICompatibleBot

_MESSAGES = [{"role": "user", "content": "hello"}]

_SAMPLING_KEYS = ("temperature", "top_p", "frequency_penalty", "presence_penalty")


class _Capture(OpenAICompatibleBot):
    """Records the request it would have sent."""

    def __init__(self, send_sampling_params=None):
        self.send_sampling_params = send_sampling_params
        self.request_params = None

    def get_api_config(self):
        config = {
            "api_key": "test-key",
            "api_base": "https://gateway.example.com/v1",
            "model": "kimi-k3",
            "default_temperature": 0.9,
            "default_top_p": 1.0,
            "default_frequency_penalty": 0.0,
            "default_presence_penalty": 0.0,
        }
        if self.send_sampling_params is not None:
            config["send_sampling_params"] = self.send_sampling_params
        return config

    def _handle_sync_response(self, request_params, api_key, api_base):
        self.request_params = request_params
        return {}


def _request(send_sampling_params=None):
    bot = _Capture(send_sampling_params)
    bot.call_with_tools(_MESSAGES, tools=None, stream=False)
    return bot.request_params


def test_sampling_params_are_sent_by_default():
    params = _request()
    assert params["temperature"] == 0.9
    assert params["top_p"] == 1.0


def test_an_explicit_true_changes_nothing():
    params = _request(True)
    assert params["temperature"] == 0.9
    assert params["top_p"] == 1.0


def test_the_opt_out_leaves_them_out():
    params = _request(False)
    for key in _SAMPLING_KEYS:
        assert key not in params
    # Everything the endpoint needs to answer is still there.
    assert params["model"] == "kimi-k3"
    assert params["messages"] == _MESSAGES
    assert params["stream"] is False


def _providers(monkeypatch, providers, bot_type):
    monkeypatch.setattr(custom_provider, "conf", lambda: {
        "custom_providers": providers,
        "bot_type": bot_type,
    })


def test_the_option_is_read_from_the_active_provider(monkeypatch):
    _providers(monkeypatch, [
        {"id": "aaaa1111", "api_base": "https://a.example.com/v1", "send_sampling_params": False},
        {"id": "bbbb2222", "api_base": "https://b.example.com/v1"},
    ], "custom:aaaa1111")
    assert custom_provider.resolve_custom_send_sampling_params() is False
    # Another provider on the same install keeps the default.
    assert custom_provider.resolve_custom_send_sampling_params("custom:bbbb2222") is True


def test_a_provider_without_the_field_keeps_the_default(monkeypatch):
    _providers(monkeypatch, [{"id": "cccc3333", "api_base": "https://c.example.com/v1"}], "custom:cccc3333")
    assert custom_provider.resolve_custom_send_sampling_params() is True


def test_an_explicit_true_keeps_the_default(monkeypatch):
    _providers(monkeypatch, [{"id": "dddd4444", "send_sampling_params": True}], "custom:dddd4444")
    assert custom_provider.resolve_custom_send_sampling_params() is True


def test_legacy_custom_mode_keeps_the_default(monkeypatch):
    _providers(monkeypatch, [], "custom")
    assert custom_provider.resolve_custom_send_sampling_params() is True


def test_an_unknown_provider_id_keeps_the_default(monkeypatch):
    _providers(monkeypatch, [{"id": "eeee5555", "send_sampling_params": False}], "custom:nothere")
    assert custom_provider.resolve_custom_send_sampling_params() is True
