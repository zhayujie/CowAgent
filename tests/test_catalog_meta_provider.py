"""The model's catalog limits must come from the provider the turn routes through."""
import pytest

from bridge.agent_bridge import AgentLLMModel
from models import model_catalog

CONF = {
    "bot_type": "openai",
    "model": "gpt-4o",
    "chat_fallback": {"enabled": True, "chain": [{"provider": "custom:backup", "model": "backup-model"}]},
}


@pytest.fixture
def model(monkeypatch, tmp_path):
    monkeypatch.setattr("bridge.agent_bridge.conf", lambda: CONF)
    monkeypatch.setattr(model_catalog, "_store_path", lambda: str(tmp_path / "catalog.json"))
    model_catalog._invalidate()
    model_catalog.save_catalog("custom:agent", [{"name": "agent-model", "context_window": 32000}])
    model_catalog.save_catalog("custom:backup", [{"name": "backup-model", "context_window": 16000}])
    yield AgentLLMModel.__new__(AgentLLMModel)
    model_catalog._invalidate()


def test_uses_the_agents_own_provider(model):
    model.set_agent_default("custom:agent", "agent-model")
    assert model.catalog_model_meta()["context_window"] == 32000


def test_uses_the_engaged_fallback_provider(model):
    model.set_agent_default("custom:agent", "agent-model")
    assert model.use_fallback()
    assert model.catalog_model_meta()["context_window"] == 16000
