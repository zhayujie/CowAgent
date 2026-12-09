"""An explicit custom embedding provider works without an API key (e.g. Ollama, LM Studio)."""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from agent.memory.embedding import factory  # noqa: E402
from agent.memory.embedding.provider import create_embedding_provider  # noqa: E402


def _build(monkeypatch, entry):
    values = {
        "embedding_provider": "custom:local01",
        "embedding_model": "nomic-embed-text",
        "custom_providers": [dict(entry, id="local01")],
    }
    cfg = lambda: dict(values)  # noqa: E731
    monkeypatch.setattr("models.custom_provider.conf", cfg)
    with mock.patch.object(config, "conf", cfg):
        return factory.create_default_embedding_provider()


def _sent_headers(provider):
    with mock.patch("requests.post") as post:
        post.return_value.json.return_value = {"data": [{"index": 0, "embedding": [1.0, 0.0]}]}
        provider.embed("hello")
    return post.call_args.kwargs["headers"]


@pytest.mark.parametrize("entry", [{"api_key": ""}, {}])
def test_keyless_custom_provider_sends_no_authorization(monkeypatch, entry):
    provider = _build(monkeypatch, dict(entry, api_base="http://localhost:11434/v1"))
    assert provider is not None
    assert "Authorization" not in _sent_headers(provider)


def test_custom_provider_key_is_still_sent(monkeypatch):
    provider = _build(monkeypatch, {"api_key": "sk-test", "api_base": "http://localhost:11434/v1"})
    assert _sent_headers(provider)["Authorization"] == "Bearer sk-test"


def test_keyless_custom_provider_without_api_base_stays_disabled(monkeypatch):
    assert _build(monkeypatch, {"api_key": ""}) is None


def test_builtin_vendor_still_requires_a_key():
    with pytest.raises(ValueError):
        create_embedding_provider(provider="openai", api_key="")
