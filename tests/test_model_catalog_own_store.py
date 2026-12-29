"""COW_MODEL_CATALOG_FILE: a model catalog kept apart from the default one."""

import json

import pytest

from agent.task import model as task_model
from common import state_dir
from config import conf
from models import model_catalog

ENV = "COW_MODEL_CATALOG_FILE"


@pytest.fixture
def shared(tmp_path, monkeypatch):
    path = tmp_path / "system" / "models.json"
    path.parent.mkdir()
    monkeypatch.setattr(state_dir, "models_catalog_file", lambda base=None: path)
    monkeypatch.delenv(ENV, raising=False)
    model_catalog._invalidate()
    yield path
    model_catalog._invalidate()


def _write(path, providers):
    path.write_text(json.dumps({"providers": providers}), encoding="utf-8")


EXISTING = {"deepseek": {"overrides": [{"name": "my-model", "capabilities": ["text"]}], "hidden": ["old"]}}


def test_unset_reads_and_writes_the_default_file(shared):
    assert not model_catalog.has_own_store()
    assert model_catalog._store_path() == str(shared)
    model_catalog.save_catalog("deepseek", [{"name": "my-model"}])
    assert json.loads(shared.read_text())["providers"]["deepseek"]["overrides"][0]["name"] == "my-model"
    assert [p.name for p in shared.parent.iterdir()] == ["models.json"]


def test_naming_the_default_file_is_not_a_separate_store(shared, monkeypatch):
    monkeypatch.setenv(ENV, "models.json")
    assert not model_catalog.has_own_store()


def test_existing_entries_carry_over_and_the_default_file_is_untouched(shared, monkeypatch):
    _write(shared, EXISTING)
    before = shared.read_bytes()
    monkeypatch.setenv(ENV, "models.other.json")
    own = shared.parent / "models.other.json"

    assert model_catalog.get_catalog("deepseek")[0]["name"] == "my-model"
    assert not own.exists(), "reading creates nothing"

    model_catalog.save_catalog("zhipu", [{"name": "new-model"}], ["gone"])
    model_catalog.remove_catalog("zhipu")
    model_catalog.save_catalog("openai", [{"name": "another"}])
    assert set(json.loads(own.read_text())["providers"]) == {"deepseek", "openai"}
    assert shared.read_bytes() == before


def test_an_emptied_own_file_does_not_fall_back_again(shared, monkeypatch):
    _write(shared, EXISTING)
    monkeypatch.setenv(ENV, "models.other.json")
    model_catalog.remove_catalog("deepseek")
    model_catalog._invalidate()
    assert model_catalog.get_catalog_map() == {}


def test_an_absolute_path_is_used_as_is(shared, tmp_path, monkeypatch):
    own = tmp_path / "elsewhere" / "catalog.json"
    monkeypatch.setenv(ENV, str(own))
    model_catalog.save_catalog("openai", [{"name": "m"}])
    assert own.exists() and not shared.exists()


def test_legacy_config_lists_are_read_but_not_migrated_away(shared, tmp_path, monkeypatch):
    import config

    legacy = {"deepseek": [{"name": "legacy-model"}]}
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({model_catalog.LEGACY_CATALOG_KEY: legacy}))
    before = config_file.read_bytes()
    monkeypatch.setattr(config, "get_data_root", lambda: str(tmp_path))
    monkeypatch.setitem(conf(), model_catalog.LEGACY_CATALOG_KEY, legacy)
    monkeypatch.setenv(ENV, "models.other.json")

    assert model_catalog.get_catalog("deepseek")[0]["name"] == "legacy-model"
    assert config_file.read_bytes() == before
    assert not shared.exists()


def test_a_task_model_known_only_to_the_own_file_resolves(shared, monkeypatch):
    _write(shared, EXISTING)
    before = shared.read_bytes()
    monkeypatch.setitem(conf(), "deepseek_api_key", "sk-test-1234567890")
    monkeypatch.setenv(ENV, "models.other.json")
    model_catalog.save_catalog("deepseek", [{"name": "only-here"}])

    assert task_model.resolve("only-here", "deepseek") == ("deepseek", "only-here")
    assert shared.read_bytes() == before
