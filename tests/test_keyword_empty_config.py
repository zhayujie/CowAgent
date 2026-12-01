"""An empty or partial `config.json` must not switch the keyword plugin off.

`Keyword.__init__` read `conf["keyword"]` straight out of the parsed file. A
config.json that exists but is `{}` -- emptied by hand, or written by a script
that only filled some keys -- raised `KeyError`, and `PluginManager.activate_plugins`
answers a plugin that fails to initialise by disabling it and *persisting*
enabled=false:

    except Exception as e:
        ... disable_plugin(name)

So the plugin stayed off across restarts even after the file was put right, and
the only recovery was `#enablep keyword`.

`plugins/banwords/banwords.py` and `plugins/godcmd/godcmd.py` fixed the same
shape for their own first key, and say why in the comment above the fallback.
"""
import json
import sys
from pathlib import Path

import plugins

plugins.instance.current_plugin_path = "./plugins/keyword"
import plugins.keyword.keyword  # noqa: E402,F401
plugins.instance.current_plugin_path = None

Keyword = plugins.instance.plugins["KEYWORD"]
keyword_module = sys.modules["plugins.keyword.keyword"]


def _init_in(tmp_path, monkeypatch, payload):
    """Run `Keyword()` against a plugin directory holding *payload*."""
    config = Path(tmp_path) / "config.json"
    config.write_text(payload, encoding="utf-8")
    monkeypatch.setattr(keyword_module, "__file__", str(Path(tmp_path) / "keyword.py"))
    return Keyword(), config


def test_an_empty_config_file_does_not_disable_the_plugin(tmp_path, monkeypatch):
    plugin, config = _init_in(tmp_path, monkeypatch, "{}")

    assert plugin.keyword == {}, "an empty keyword table is a valid, quiet plugin"
    assert json.loads(config.read_text(encoding="utf-8")) == {"keyword": {}}


def test_a_config_missing_the_keyword_key_is_repaired_in_place(tmp_path, monkeypatch):
    plugin, config = _init_in(tmp_path, monkeypatch, '{"greeting": "hi"}')

    assert plugin.keyword == {}
    assert json.loads(config.read_text(encoding="utf-8")) == {"greeting": "hi", "keyword": {}}


def test_a_keyword_table_that_is_not_a_mapping_is_replaced(tmp_path, monkeypatch):
    """`on_handle_context` does `content in self.keyword`, which needs a dict."""
    plugin, _ = _init_in(tmp_path, monkeypatch, '{"keyword": []}')

    assert plugin.keyword == {}


def test_a_populated_config_is_used_unchanged(tmp_path, monkeypatch):
    payload = '{"keyword": {"hello": "world"}}'
    plugin, config = _init_in(tmp_path, monkeypatch, payload)

    assert plugin.keyword == {"hello": "world"}
    assert config.read_text(encoding="utf-8") == payload, "a healthy file must not be rewritten"


def test_a_read_only_plugin_directory_still_initialises(tmp_path, monkeypatch):
    """Packaged builds ship a read-only tree; the defaults are enough to run."""
    def refuse(*args, **kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr(keyword_module, "write_json_atomic", refuse)

    plugin, _ = _init_in(tmp_path, monkeypatch, "{}")

    assert plugin.keyword == {}
