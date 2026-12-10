"""An exported variable must be able to come back in.

`load_config` imports environment variables into config, and `CONFIG_TO_ENV`
exports config keys back out for skill subprocesses. The import pass used to look
each variable up by its own lowercased name, so it only worked when the two
spellings happened to be related -- and several are not:

* `OPENAI_API_KEY` feeds `open_ai_api_key` (the conventional name everyone sets,
  versus this project's historical key).
* entries naming a key the config does not register at all were dropped with no
  log line, e.g. `MOONSHOT_API_BASE`, `ARK_API_BASE`, `QQ_APP_ID`.

Both failures are silent, which is what makes them worth a test rather than a
fix alone.

Two pairs of names are deliberately exceptions, because their variable and their
key carry the same name and that would make the variable an override rather than
an alias:

* `QQ_APP_ID` / `QQ_APP_SECRET` may only fill an empty key. They were never
  importable before, so nothing relies on the override, and the export pass
  writes them back out on every startup -- a value saved in config.json reverted
  on the next `load_config()`.
* `DASHSCOPE_API_BASE` / `MINIMAX_API_BASE` are written but never read back, as
  `skills/image-generation/scripts/generate.py` takes them as host roots and
  appends `/api/v1` itself while the bots expect the versioned base.
"""
import json
import os

import config as config_module


def _load_with(tmp_path, monkeypatch, env):
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    previous = config_module.config
    try:
        config_module.load_config()
        return dict(config_module.conf())
    finally:
        config_module.config = previous


def _load_saved(tmp_path, monkeypatch, saved, env=None):
    """Run a load whose config.json already holds `saved`."""
    (tmp_path / "config.json").write_text(json.dumps(saved))
    return _load_with(tmp_path, monkeypatch, env or {})


def test_every_exported_key_is_registered():
    """`CONFIG_TO_ENV` naming an unregistered key is a variable that never lands."""
    missing = sorted(k for k in config_module.CONFIG_TO_ENV
                     if k not in config_module.available_setting)

    assert missing == []


def test_every_registered_key_is_lowercase():
    """Env names arrive lowercased, so a capitalised key can never be matched."""
    capitalised = sorted(k for k in config_module.available_setting if k != k.lower())

    assert capitalised == []


def test_the_export_table_has_no_duplicate_env_names():
    names = list(config_module.CONFIG_TO_ENV.values())
    duplicated = sorted({n for n in names if names.count(n) > 1})

    assert duplicated == []


def test_the_conventional_openai_name_reaches_the_config_key(tmp_path, monkeypatch):
    """`OPENAI_API_KEY` is what every deployment template and skill doc uses."""
    loaded = _load_with(tmp_path, monkeypatch, {"OPENAI_API_KEY": "sk-conventional"})

    assert loaded.get("open_ai_api_key") == "sk-conventional"


def test_the_historical_openai_name_still_works(tmp_path, monkeypatch):
    """Control: docker-compose sets OPEN_AI_API_KEY, which must keep working."""
    loaded = _load_with(tmp_path, monkeypatch, {"OPEN_AI_API_KEY": "sk-historical"})

    assert loaded.get("open_ai_api_key") == "sk-historical"


def test_every_endpoint_in_the_table_can_be_set_from_the_environment(tmp_path, monkeypatch):
    """One variable per entry, each asserted against the key the table names."""
    endpoints = {
        "MOONSHOT_API_BASE": "moonshot_base_url",
        "ARK_API_BASE": "ark_base_url",
    }
    env = {name: f"https://{name.lower()}.example.test/v1" for name in endpoints}

    loaded = _load_with(tmp_path, monkeypatch, env)

    for env_name, key in endpoints.items():
        assert loaded.get(key) == env[env_name], f"{env_name} did not reach config['{key}']"


def test_the_skill_facing_bases_are_exported_but_never_imported(tmp_path, monkeypatch):
    """`generate.py` appends `/api/v1` to the host root it reads; the bots don't."""
    for name in ("DASHSCOPE_API_BASE", "MINIMAX_API_BASE"):
        monkeypatch.setenv(name, "")
    _load_saved(tmp_path, monkeypatch, {
        "dashscope_api_base": "https://saved.example.test/api/v1",
        "minimax_api_base": "https://saved.example.test/v1",
    })

    # Exported for the skill subprocess...
    assert os.environ.get("DASHSCOPE_API_BASE") == "https://saved.example.test/api/v1"
    assert os.environ.get("MINIMAX_API_BASE") == "https://saved.example.test/v1"

    # ...and a host-root value in the shell must not replace the versioned one.
    monkeypatch.setenv("DASHSCOPE_API_BASE", "https://shell.example.test")
    again = _load_saved(tmp_path, monkeypatch, {
        "dashscope_api_base": "https://saved.example.test/api/v1",
    })
    assert again.get("dashscope_api_base") == "https://saved.example.test/api/v1"


def test_the_qq_credentials_can_be_set_from_the_environment(tmp_path, monkeypatch):
    loaded = _load_with(tmp_path, monkeypatch,
                        {"QQ_APP_ID": "qq-app-102030405", "QQ_APP_SECRET": "s3cret"})

    assert loaded.get("qq_app_id") == "qq-app-102030405"
    assert loaded.get("qq_app_secret") == "s3cret"


def test_an_ambient_qq_variable_does_not_replace_a_saved_value(tmp_path, monkeypatch):
    """Nothing imported QQ_APP_ID before this table, so it must not start winning."""
    loaded = _load_saved(tmp_path, monkeypatch,
                         {"qq_app_id": "app-from-config", "qq_app_secret": "secret-from-config"},
                         {"QQ_APP_ID": "app-from-shell", "QQ_APP_SECRET": "secret-from-shell"})

    assert loaded.get("qq_app_id") == "app-from-config"
    assert loaded.get("qq_app_secret") == "secret-from-config"


def test_a_reload_after_a_config_write_keeps_the_new_qq_app_id(tmp_path, monkeypatch):
    """The export pass writes QQ_APP_ID out at startup, so the reload used to
    read that copy back and restore the id the user had just replaced."""
    monkeypatch.setenv("QQ_APP_ID", "")
    first = _load_saved(tmp_path, monkeypatch, {"qq_app_id": "app-old"})
    assert first.get("qq_app_id") == "app-old"
    assert os.environ.get("QQ_APP_ID") == "app-old", "this is the copy the export pass left"

    second = _load_saved(tmp_path, monkeypatch, {"qq_app_id": "app-new"})

    assert second.get("qq_app_id") == "app-new"


def test_a_name_that_is_still_not_a_key_is_still_ignored(tmp_path, monkeypatch):
    """Control: the alias lookup must not become a wildcard."""
    loaded = _load_with(tmp_path, monkeypatch, {"NOT_A_COW_KEY_AT_ALL": "x"})

    assert "not_a_cow_key_at_all" not in loaded


def test_a_saved_key_wins_over_the_conventional_alias(tmp_path, monkeypatch):
    """`OPENAI_API_KEY` is commonly exported for other tools on the same shell,
    so an alias must not outrank the key the user saved in config.json."""
    loaded = _load_saved(tmp_path, monkeypatch,
                         {"open_ai_api_key": "sk-from-config-json"},
                         {"OPENAI_API_KEY": "sk-from-shell"})

    assert loaded.get("open_ai_api_key") == "sk-from-config-json"


def test_a_reload_after_a_config_write_keeps_the_new_value(tmp_path, monkeypatch):
    """The export pass writes every key back out, so a later load must not read
    that copy back in and undo what `/config` just saved."""
    monkeypatch.setenv("OPENAI_API_KEY", "")  # no ambient value; restored at teardown
    first = _load_saved(tmp_path, monkeypatch, {"open_ai_api_key": "sk-before"})
    assert first.get("open_ai_api_key") == "sk-before"
    # This is the copy the export pass handed to skill subprocesses.
    assert os.environ.get("OPENAI_API_KEY") == "sk-before"

    second = _load_saved(tmp_path, monkeypatch, {"open_ai_api_key": "sk-after"})

    assert second.get("open_ai_api_key") == "sk-after"


def test_a_same_name_variable_still_overrides_a_saved_key(tmp_path, monkeypatch):
    """Control: docker-compose sets OPEN_AI_API_KEY and relies on it winning."""
    loaded = _load_saved(tmp_path, monkeypatch,
                         {"open_ai_api_key": "sk-from-config-json"},
                         {"OPEN_AI_API_KEY": "sk-from-env"})

    assert loaded.get("open_ai_api_key") == "sk-from-env"
