"""The automatic embedding choice only takes a third-party endpoint that serves embeddings."""
import asyncio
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
    factory._probe_results.clear()
    monkeypatch.delenv("LINKAI_API_KEY", raising=False)
    monkeypatch.setattr("models.cowagent_provider.resolve_cowagent_credentials", lambda: ("", ""))
    yield
    factory._probe_results.clear()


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
    key = next(iter(factory._probe_results))
    factory._probe_results[key] = (False, 0)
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


# The Coding Plan guide puts a vendor's chat endpoint behind the OpenAI key.
CODING_PLAN = {"open_ai_api_key": "sk-plan", "open_ai_api_base": "https://coding.example.com/v1"}


def test_chat_only_server_behind_the_openai_key_stays_keyword_only(monkeypatch):
    provider, calls = _build(monkeypatch, CODING_PLAN, probe=ValueError("404"))
    assert provider is None and calls == ["https://coding.example.com/v1"]


def test_chat_only_server_behind_the_openai_key_leaves_the_next_choice(monkeypatch):
    provider, _ = _build(monkeypatch, {**CODING_PLAN, "linkai_api_key": "sk-linkai"}, probe=ValueError("404"))
    assert provider.api_base == "https://api.link-ai.tech/v1"


def test_relay_behind_the_openai_key_is_used_when_it_serves_embeddings(monkeypatch):
    provider, calls = _build(monkeypatch, CODING_PLAN)
    assert provider.api_base == "https://coding.example.com/v1" and len(calls) == 1
    _, calls = _build(monkeypatch, CODING_PLAN)
    assert calls == []


@pytest.mark.parametrize("error", [ConnectionError("offline"), TimeoutError("slow")])
def test_relay_that_gives_no_answer_is_kept(monkeypatch, error):
    # Notes indexed without vectors would not get them once the relay is back.
    provider, _ = _build(monkeypatch, CODING_PLAN, probe=error)
    assert isinstance(provider, OpenAIEmbeddingProvider)
    provider, calls = _build(monkeypatch, CODING_PLAN, probe=ValueError("404"))
    assert provider is None and len(calls) == 1


def test_notes_are_searchable_by_keyword_behind_a_chat_only_server(monkeypatch, tmp_path):
    from agent.memory import MemoryConfig, MemoryManager

    provider, _ = _build(monkeypatch, CODING_PLAN, probe=ValueError("404"))
    monkeypatch.setattr(OpenAIEmbeddingProvider, "_call_api", mock.Mock(side_effect=ValueError("404")))
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2027-01-01.md").write_text("The cat is called Momo.\n", encoding="utf-8")
    manager = MemoryManager(MemoryConfig(workspace_root=str(tmp_path)), embedding_provider=provider)
    try:
        asyncio.run(manager.sync())
        results = asyncio.run(manager.search("Momo"))
        assert [r.path for r in results] == ["memory/2027-01-01.md"]
    finally:
        manager.close()


def test_probe_raises_on_http_error():
    p = OpenAIEmbeddingProvider(api_key="sk-test", api_base="https://llm.example.com/v1")
    resp = mock.Mock(status_code=404, text="not found")
    import requests
    resp.raise_for_status.side_effect = requests.exceptions.HTTPError(response=resp)
    with mock.patch("requests.post", return_value=resp) as post:
        with pytest.raises(ValueError):
            p.probe()
    assert post.call_args.kwargs["timeout"] == 10


def test_server_error_does_not_drop_the_endpoint(monkeypatch):
    class _HTTPError(Exception):
        response = mock.Mock(status_code=502)

    error = ValueError("Embedding API request failed: 502")
    error.__context__ = _HTTPError()
    provider, _ = _build(monkeypatch, CODING_PLAN, probe=error)
    assert isinstance(provider, OpenAIEmbeddingProvider)
