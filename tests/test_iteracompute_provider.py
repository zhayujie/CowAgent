# encoding:utf-8
"""Unit tests for the built-in IteraCompute OpenAI-compatible provider."""

import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config as config_module
from channel.web.api.config import ConfigHandler
from channel.web.api.models import ModelsHandler, _row_to_catalog_entry
from channel.web.core.providers import PROVIDER_MODELS
from common import const
from models.bot_factory import create_bot
from models.chatgpt.chat_gpt_bot import ChatGPTBot
from models.iteracompute_provider import resolve_iteracompute_credentials
from models.openai import responses_adapter


def test_iteracompute_provider_registered_in_catalog_and_config():
    assert const.ITERACOMPUTE == "iteracompute"
    assert const.ITERACOMPUTE_API_BASE == "https://api.iteracompute.com/v1"
    meta = PROVIDER_MODELS["iteracompute"]
    assert meta["label"] == "IteraCompute"
    assert meta["api_key_field"] == "iteracompute_api_key"
    assert meta["api_base_key"] == "iteracompute_api_base"
    assert meta["api_base_default"] == "https://api.iteracompute.com/v1"
    assert "deepseek/deepseek-v4.1-flash" in meta["models"]
    assert "iteracompute_api_key" in ConfigHandler.EDITABLE_KEYS
    assert "iteracompute_api_base" in ConfigHandler.EDITABLE_KEYS
    assert config_module.CONFIG_TO_ENV["iteracompute_api_key"] == "ITERACOMPUTE_API_KEY"
    assert config_module.CONFIG_TO_ENV["iteracompute_api_base"] == "ITERACOMPUTE_API_BASE"


def test_iteracompute_credentials_and_bot_isolation(monkeypatch):
    monkeypatch.delenv("ITERACOMPUTE_API_KEY", raising=False)
    monkeypatch.delenv("ITERACOMPUTE_API_BASE", raising=False)
    fake_conf = {
        "bot_type": const.ITERACOMPUTE,
        "model": "anthropic/claude-sonnet-5-5",
        "open_ai_api_key": "sk-openai-unrelated",
        "open_ai_api_base": "https://api.openai.com/v1",
        "iteracompute_api_key": "ic-live-test-key",
        "iteracompute_api_base": "",
    }
    with patch("models.iteracompute_provider.conf", return_value=fake_conf),             patch("models.chatgpt.chat_gpt_bot.conf", return_value=fake_conf):
        key, base = resolve_iteracompute_credentials()
        assert key == "ic-live-test-key"
        assert base == "https://api.iteracompute.com/v1"

        bot = create_bot(const.ITERACOMPUTE)
        assert isinstance(bot, ChatGPTBot)
        api_cfg = bot.get_api_config()
        assert api_cfg["api_key"] == "ic-live-test-key"
        assert api_cfg["api_base"] == "https://api.iteracompute.com/v1"
        assert api_cfg["model"] == "anthropic/claude-sonnet-5-5"
        assert api_cfg["api_type"] == responses_adapter.API_TYPE_CHAT


def test_iteracompute_missing_key_never_falls_back_to_openai_key(monkeypatch):
    monkeypatch.delenv("ITERACOMPUTE_API_KEY", raising=False)
    monkeypatch.delenv("ITERACOMPUTE_API_BASE", raising=False)
    fake_conf = {
        "open_ai_api_key": "sk-openai-secret",
        "open_ai_api_base": "https://api.openai.com/v1",
        "iteracompute_api_key": "",
        "iteracompute_api_base": "https://custom.iteracompute.example/v1/",
    }
    with patch("models.iteracompute_provider.conf", return_value=fake_conf):
        key, base = resolve_iteracompute_credentials()
        assert key == ""
        assert base == "https://custom.iteracompute.example/v1"


def test_iteracompute_web_provider_reset_restores_default_base():
    local_cfg = {
        "iteracompute_api_key": "ic-key",
        "iteracompute_api_base": "https://proxy.example.com/v1",
    }
    file_cfg = {}
    with patch("channel.web.api.models.conf", return_value=local_cfg),             patch.object(ModelsHandler, "_read_file_config", return_value=file_cfg),             patch.object(ModelsHandler, "_write_file_config"),             patch.object(ModelsHandler, "_reset_bridge"):
        out = json.loads(ModelsHandler()._handle_delete_provider({"provider_id": "iteracompute"}))
    assert out["status"] == "success"
    assert file_cfg == {
        "iteracompute_api_key": "",
        "iteracompute_api_base": "https://api.iteracompute.com/v1",
    }
    assert local_cfg["iteracompute_api_base"] == "https://api.iteracompute.com/v1"


def test_iteracompute_empty_base_restored_on_load_config(tmp_path, monkeypatch):
    (tmp_path / "config.json").write_text(
        json.dumps({"iteracompute_api_base": ""}), encoding="utf-8",
    )
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ITERACOMPUTE_API_BASE", raising=False)
    monkeypatch.setattr(config_module, "config", config_module.config)
    config_module.load_config()
    assert config_module.conf().get("iteracompute_api_base") == "https://api.iteracompute.com/v1"


def test_iteracompute_model_disclosure_discovery_tags():
    chat_row = {
        "id": "anthropic/claude-sonnet-5-5",
        "context_window": 1000000,
        "max_output_tokens": 128000,
        "model_disclosure": {
            "request_contract": {
                "gateway_endpoints": ["/v1/chat/completions", "/v1/responses", "/v1/messages"],
            },
            "model_parameters": {
                "features": {"vision": True, "tools": True, "reasoning": True},
            },
        },
    }
    assert _row_to_catalog_entry(chat_row["id"], chat_row) == {
        "name": "anthropic/claude-sonnet-5-5",
        "capabilities": ["text", "vision"],
        "context_window": 1000000,
        "max_output_tokens": 128000,
    }

    video_row = {
        "id": "happyhorse/happyhorse-1.1-t2v",
        "model_disclosure": {
            "request_contract": {
                "gateway_endpoints": ["/v1/videos", "/v1/videos/{video_id}"],
            },
            "model_parameters": {"features": {"vision": False}},
        },
    }
    assert _row_to_catalog_entry(video_row["id"], video_row)["capabilities"] == ["video"]

    image_row = {
        "id": "gemini/gemini-nano-banana-2.1",
        "model_disclosure": {
            "request_contract": {
                "gateway_endpoints": ["/v1/images/generations", "/v1/images/edits"],
            },
            "model_parameters": {"features": {"vision": True}},
        },
    }
    assert _row_to_catalog_entry(image_row["id"], image_row)["capabilities"] == ["image"]

    tts_row = {
        "id": "minimax/speech-2.8-hd",
        "model_disclosure": {
            "request_contract": {
                "gateway_endpoints": ["/v1/audio/speech"],
            },
        },
    }
    assert _row_to_catalog_entry(tts_row["id"], tts_row)["capabilities"] == ["tts"]
