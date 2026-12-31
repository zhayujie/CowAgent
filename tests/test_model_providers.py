from bridge.agent_bridge import AgentLLMModel
from models import model_catalog


def test_unset_allows_every_provider(monkeypatch):
    monkeypatch.delenv("COW_MODEL_PROVIDERS", raising=False)
    assert model_catalog.provider_allowed("deepseek")
    assert AgentLLMModel._usable_pin("deepseek", "m") == ("deepseek", "m")


def test_a_pin_on_another_provider_is_ignored(monkeypatch):
    monkeypatch.setenv("COW_MODEL_PROVIDERS", "linkai")
    assert AgentLLMModel._usable_pin("deepseek", "m") == (None, None)
    assert AgentLLMModel._usable_pin("linkai", "m") == ("linkai", "m")
    assert AgentLLMModel._usable_pin(None, "m") == (None, "m")


def test_web_models_page_offers_only_listed_providers(monkeypatch):
    from channel.web.api.models import ModelsHandler

    overview = [{"id": "cowagent"}, {"id": "moonshot"}, {"id": "deepseek"}]
    capabilities = lambda: {"chat": {"providers": ["cowagent", "deepseek", "moonshot"]},
                            "image": {"providers": ["cowagent", "openai"]}}

    monkeypatch.delenv("COW_MODEL_PROVIDERS", raising=False)
    assert ModelsHandler._offered(list(overview), capabilities()) == (overview, capabilities())

    monkeypatch.setenv("COW_MODEL_PROVIDERS", "moonshot")
    providers, offered = ModelsHandler._offered(list(overview), capabilities())
    assert [p["id"] for p in providers] == ["moonshot", "deepseek"]
    assert offered["chat"]["providers"] == ["moonshot"]
    assert offered["image"]["providers"] == ["openai"]
