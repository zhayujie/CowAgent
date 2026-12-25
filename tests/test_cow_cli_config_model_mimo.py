"""``/config model <mimo model>`` must switch bot_type to the MiMo bot.

``cow_cli`` re-infers ``bot_type`` from the new model name when one is already
set, because the Bridge and the Agent use a configured ``bot_type`` before
looking at the model. Its prefix table had no ``mimo-`` entry, so switching to
a Xiaomi MiMo model wrote ``bot_type: openai`` and every request went to the
OpenAI bot with the MiMo model name.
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


@pytest.mark.parametrize("model", [const.MIMO_V2_6_PRO, const.MIMO_V2_6_FLASH, const.MIMO_V2_FLASH])
def test_mimo_models_resolve_to_the_mimo_bot(model):
    assert CowCliPlugin._resolve_bot_type_for_model(model) == const.MIMO


def test_config_model_switches_bot_type_to_mimo(tmp_path, monkeypatch):
    import config

    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"model": "deepseek-flash", "bot_type": const.DEEPSEEK}),
                           encoding="utf-8")
    live = {"model": "deepseek-flash", "bot_type": const.DEEPSEEK}
    monkeypatch.setattr(config, "conf", lambda: live)
    monkeypatch.setattr(config, "get_data_root", lambda: str(tmp_path))
    monkeypatch.setattr(config, "load_config", lambda: live.update(json.loads(config_path.read_text())))

    reply = CowCliPlugin()._config_set("model", const.MIMO_V2_6_PRO)

    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["model"] == const.MIMO_V2_6_PRO
    assert saved["bot_type"] == const.MIMO
    assert f"bot_type: {const.DEEPSEEK} → {const.MIMO}" in reply
