"""Default embedding falls back to the chat model's custom provider only when it serves embeddings."""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from agent.memory.embedding import factory  # noqa: E402
from agent.memory.embedding.provider import OpenAIEmbeddingProvider  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    factory._custom_probe_results.clear()
    monkeypatch.delenv("LINKAI_API_KEY", raising=False)
    monkeypatch.setattr("models.cowagent_provider.resolve_cowagent_credentials", lambda: ("", ""))
    yield
    factory._custom_probe_results.clear()


def _build(monkeypatch, values, probe=None):
    calls = []

    def fake_probe(self, timeout=10):
        calls.append(self.api_base)
        if probe:
            raise probe

    monkeypatch.setattr(OpenAIEmbeddingProvider, "probe", fake_probe)
    cfg = lambda: dict(values)  # noqa: E731
    monkeypatch.setattr("models.custom_provider.conf", cfg)
    with mock.patch.object(config, "conf", cfg):
        return factory.create_default_embedding_provider(), calls


def test_legacy_custom_provider_is_used_when_it_serves_embeddings(monkeypatch):
    provider, calls = _build(monkeypatch, {
        "bot_type": "custom", "custom_api_key": "sk-test", "custom_api_base": "https://llm.example.com/v1/",
    })
    assert isinstance(provider, OpenAIEmbeddingProvider)
    assert provider.api_base == "https://llm.example.com/v1"
    assert provider.model == "text-embedding-3-small" and provider.dimensions == 1536
    assert calls == ["https://llm.example.com/v1"]


def test_multi_custom_provider_uses_its_entry_and_headers(monkeypatch):
    provider, _ = _build(monkeypatch, {
        "bot_type": "custom:abc",
        "custom_providers": [{"id": "abc", "api_key": "sk-entry", "api_base": "https://p.example.com/v1",
                              "headers": {"X-Team": "a"}}],
    })
    assert provider.api_key == "sk-entry"
    assert provider.api_base == "https://p.example.com/v1"
    assert provider.extra_headers == {"X-Team": "a"}


def test_endpoint_without_embeddings_stays_keyword_only(monkeypatch):
    values = {"bot_type": "custom", "custom_api_key": "sk-test", "custom_api_base": "https://llm.example.com/v1"}
    provider, calls = _build(monkeypatch, values, probe=ValueError("404"))
    assert provider is None and len(calls) == 1

    # A failed probe is not repeated on every session init ...
    provider, calls = _build(monkeypatch, values, probe=ValueError("404"))
    assert provider is None and calls == []

    # ... but is retried once the retry window has passed.
    key = next(iter(factory._custom_probe_results))
    factory._custom_probe_results[key] = (False, 0)
    provider, calls = _build(monkeypatch, values)
    assert isinstance(provider, OpenAIEmbeddingProvider) and len(calls) == 1


def test_successful_probe_is_cached(monkeypatch):
    values = {"bot_type": "custom", "custom_api_key": "sk-test", "custom_api_base": "https://llm.example.com/v1"}
    _build(monkeypatch, values)
    provider, calls = _build(monkeypatch, values)
    assert isinstance(provider, OpenAIEmbeddingProvider) and calls == []


@pytest.mark.parametrize("values", [
    {"bot_type": "openai_compatible_other", "custom_api_key": "sk-test", "custom_api_base": "https://x/v1"},
    {"bot_type": "custom", "custom_api_key": "", "custom_api_base": "https://x/v1"},
    {"bot_type": "custom", "custom_api_key": "sk-test", "custom_api_base": ""},
])
def test_not_custom_or_incomplete_is_not_probed(monkeypatch, values):
    provider, calls = _build(monkeypatch, values)
    assert provider is None and calls == []


def test_configured_openai_key_wins_over_custom(monkeypatch):
    provider, calls = _build(monkeypatch, {
        "open_ai_api_key": "sk-openai",
        "bot_type": "custom", "custom_api_key": "sk-test", "custom_api_base": "https://llm.example.com/v1",
    })
    assert provider.api_base == "https://api.openai.com/v1" and calls == []


def test_probe_raises_on_http_error():
    p = OpenAIEmbeddingProvider(api_key="sk-test", api_base="https://llm.example.com/v1")
    resp = mock.Mock(status_code=404, text="not found")
    import requests
    resp.raise_for_status.side_effect = requests.exceptions.HTTPError(response=resp)
    with mock.patch("requests.post", return_value=resp) as post:
        with pytest.raises(ValueError):
            p.probe()
    assert post.call_args.kwargs["timeout"] == 10
