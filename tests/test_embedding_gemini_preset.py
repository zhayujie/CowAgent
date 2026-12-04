# encoding:utf-8
"""The `gemini` embedding provider is a preset: it fills in Google's
OpenAI-compatible base URL and the model name, so only the API key has to be
configured. The returned vector is sliced to the index width on the client
because the compatibility layer is not assumed to honour a `dimensions` param.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.memory.embedding.provider import (
    EMBEDDING_VENDORS,
    OpenAIEmbeddingProvider,
    create_embedding_provider,
)

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"


def test_preset_points_at_the_openai_compatible_endpoint():
    meta = EMBEDDING_VENDORS["gemini"]
    assert meta["default_base_url"] == GEMINI_BASE
    assert meta["default_model"] == "gemini-embedding-2"
    assert meta["default_dimensions"] == 1024
    assert meta["supports_dim_param"] is False
    assert meta["needs_client_truncate"] is True
    assert meta["needs_client_normalize"] is True


def test_factory_builds_the_preset_from_its_defaults():
    provider = create_embedding_provider(provider="gemini", api_key="test-key")
    assert isinstance(provider, OpenAIEmbeddingProvider)
    assert provider.model == "gemini-embedding-2"
    assert provider.api_base == GEMINI_BASE
    assert provider.dimensions == 1024
    assert provider.needs_client_truncate is True
    assert provider.needs_client_normalize is True


def test_request_url_keeps_a_single_slash():
    provider = create_embedding_provider(provider="gemini", api_key="test-key")
    assert f"{provider.api_base}/embeddings" == GEMINI_BASE + "/embeddings"


def test_native_width_vector_is_sliced_and_renormalized():
    provider = create_embedding_provider(provider="gemini", api_key="test-key")
    out = provider._post_process([3.0] * 3072)
    assert len(out) == 1024
    assert abs(sum(v * v for v in out) - 1.0) < 1e-9


def test_explicit_dimensions_override_the_preset():
    provider = create_embedding_provider(provider="gemini", api_key="test-key", dimensions=768)
    assert provider.dimensions == 768
    assert len(provider._post_process([2.0] * 3072)) == 768


def test_the_key_is_read_from_gemini_api_key(monkeypatch):
    import config
    from agent.memory.embedding import factory

    monkeypatch.setattr(config, "conf", lambda: {"gemini_api_key": "from-config"})
    assert factory._resolve_api_key("gemini") == "from-config"


def test_an_unset_key_resolves_to_empty(monkeypatch):
    import config
    from agent.memory.embedding import factory

    monkeypatch.setattr(config, "conf", lambda: {})
    assert factory._resolve_api_key("gemini") == ""
