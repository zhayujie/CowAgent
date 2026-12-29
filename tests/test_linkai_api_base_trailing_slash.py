"""A trailing slash on linkai_api_base must not produce '//v1/...' URLs.

The LinkAI gateway answers 404 for a double-slash path, so the summary,
midjourney and app-info plugin calls and the LinkAI embedding fallback all
broke with a base like 'https://api.link-ai.tech/'.
"""
from types import SimpleNamespace

import pytest

import plugins

plugins.instance.current_plugin_path = "./plugins/linkai"
from plugins.linkai import midjourney, summary, utils  # noqa: E402
plugins.instance.current_plugin_path = None

BASES = ["https://api.link-ai.tech", "https://api.link-ai.tech/"]


def _conf(base):
    values = {"linkai_api_base": base, "linkai_api_key": "test-key"}
    return lambda: SimpleNamespace(get=lambda k, d=None: values.get(k, d))


@pytest.mark.parametrize("base", BASES)
def test_summary_url(monkeypatch, base):
    monkeypatch.setattr(summary, "conf", _conf(base))
    seen = {}

    def fake_post(url, **kwargs):
        seen["url"] = url
        return SimpleNamespace(status_code=500, json=lambda: {})

    monkeypatch.setattr(summary.requests, "post", fake_post)
    summary.LinkSummary().summary_url("https://example.com/a", "app")
    assert seen["url"] == "https://api.link-ai.tech/v1/summary/url"


@pytest.mark.parametrize("base", BASES)
def test_fetch_app_plugin_url(monkeypatch, base):
    monkeypatch.setattr(utils, "conf", _conf(base))
    seen = {}

    def fake_get(url, **kwargs):
        seen["url"] = url
        return SimpleNamespace(status_code=500, json=lambda: {})

    monkeypatch.setattr(utils.requests, "get", fake_get)
    utils.Util.fetch_app_plugin("app", "plugin")
    assert seen["url"] == "https://api.link-ai.tech/v1/app/info"


@pytest.mark.parametrize("base", BASES)
def test_midjourney_base_url(monkeypatch, base):
    monkeypatch.setattr(midjourney, "conf", _conf(base))
    bot = midjourney.MJBot({}, lambda *_: None)
    try:
        assert bot.base_url == "https://api.link-ai.tech/v1/img/midjourney"
    finally:
        bot.event_loop.close()


@pytest.mark.parametrize("base", BASES)
def test_linkai_embedding_api_base(monkeypatch, base):
    import config
    from agent.memory.embedding import factory, provider
    from models import cowagent_provider

    monkeypatch.setattr(config, "conf", _conf(base))
    monkeypatch.setattr(cowagent_provider, "resolve_cowagent_credentials", lambda: ("", ""))
    monkeypatch.setattr(factory, "_init_custom_chat_provider", lambda: None)
    monkeypatch.setattr(factory, "_log_provider_once", lambda *_: None)
    seen = {}

    def fake_create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(model=kwargs["model"], dimensions=1536)

    monkeypatch.setattr(provider, "create_embedding_provider", fake_create)
    factory._init_legacy_provider()
    assert seen["provider"] == "linkai"
    assert seen["api_base"] == "https://api.link-ai.tech/v1"
