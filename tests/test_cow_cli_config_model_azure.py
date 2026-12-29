"""``/config model <deployment>`` must keep the Azure bot when use_azure_chatgpt is on.

With ``use_azure_chatgpt`` the model is an Azure deployment name, which says
nothing about the vendor. ``cow_cli`` re-infers ``bot_type`` from the new model
name when one is already set, and its resolver fell through to ``openai`` for
any unknown name, so ``/config model`` moved an Azure setup onto the plain
OpenAI bot.
"""
import json
import os

import pytest

import plugins
from common import const

_old_plugin_path = plugins.instance.current_plugin_path
plugins.instance.current_plugin_path = os.path.join(os.getcwd(), "plugins", "cow_cli")
try:
    import plugins.cow_cli.cow_cli  # noqa: F401  (registers COW_CLI)
finally:
    plugins.instance.current_plugin_path = _old_plugin_path

CowCliPlugin = plugins.instance.plugins["COW_CLI"]


def _use_config(monkeypatch, live):
    import config

    monkeypatch.setattr(config, "conf", lambda: live)


@pytest.mark.parametrize("model", ["gpt-4o", "my-prod-deployment"])
def test_azure_deployments_resolve_to_the_azure_bot(monkeypatch, model):
    _use_config(monkeypatch, {"use_azure_chatgpt": True})
    assert CowCliPlugin._resolve_bot_type_for_model(model) == const.CHATGPTONAZURE


def test_vendor_prefixes_still_win_with_azure(monkeypatch):
    _use_config(monkeypatch, {"use_azure_chatgpt": True})
    assert CowCliPlugin._resolve_bot_type_for_model("deepseek-chat") == const.DEEPSEEK
    assert CowCliPlugin._resolve_bot_type_for_model("claude-sonnet-4-5") == const.CLAUDEAPI


def test_without_azure_unknown_models_stay_openai(monkeypatch):
    _use_config(monkeypatch, {})
    assert CowCliPlugin._resolve_bot_type_for_model("gpt-4o") == const.OPENAI


def test_config_model_keeps_azure_bot_type(tmp_path, monkeypatch):
    import config

    initial = {"model": "gpt-4o", "bot_type": const.CHATGPTONAZURE, "use_azure_chatgpt": True}
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(initial), encoding="utf-8")
    live = dict(initial)
    monkeypatch.setattr(config, "conf", lambda: live)
    monkeypatch.setattr(config, "get_data_root", lambda: str(tmp_path))
    monkeypatch.setattr(config, "load_config", lambda: live.update(json.loads(config_path.read_text())))

    CowCliPlugin()._config_set("model", "gpt-4o-mini-prod")

    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["model"] == "gpt-4o-mini-prod"
    assert saved["bot_type"] == const.CHATGPTONAZURE
