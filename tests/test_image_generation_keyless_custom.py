"""A custom image provider works without an API key (e.g. Ollama, LM Studio)."""

import importlib.util
import json
from pathlib import Path
from unittest import mock

import pytest

from agent.skills.config import (
    get_missing_requirements,
    has_custom_provider,
    should_include_skill,
)
from agent.skills.frontmatter import parse_metadata
from agent.skills.types import Skill, SkillEntry

SCRIPT_PATH = Path(__file__).parents[1] / "skills" / "image-generation" / "scripts" / "generate.py"
SPEC = importlib.util.spec_from_file_location(
    "image_generation_keyless",
    SCRIPT_PATH,
)
image_generation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(image_generation)


def _env_payload(entry):
    payload = {"id": "local01", "model": "llava"}
    payload.update(entry)
    return json.dumps(payload)


def _providers(monkeypatch, entry, model="llava"):
    monkeypatch.setenv(
        "SKILL_IMAGE_GENERATION_CUSTOM_PROVIDER",
        _env_payload(entry),
    )
    return image_generation._build_providers(model, provider_id="custom:local01")


def _sent_headers(provider):
    with mock.patch.object(image_generation.requests, "post") as post:
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"data": []}
        provider._post_json(
            "http://localhost:11434/v1/images/generations",
            {"model": "llava", "prompt": "a cat"},
        )
    return post.call_args.kwargs["headers"]


def _image_skill_entry():
    return SkillEntry(
        Skill("image-generation", "Test", "", "", "custom", ""),
        parse_metadata({"metadata": {"requires": {"anyEnv": ["COW_TEST_MISSING_KEY"]}}}),
    )


@pytest.mark.parametrize("entry", [{"api_key": ""}, {"api_key": "   "}, {}])
def test_keyless_custom_provider_sends_no_authorization(monkeypatch, entry):
    providers = _providers(
        monkeypatch,
        dict(entry, api_base="http://localhost:11434/v1"),
    )
    assert len(providers) == 1
    _, provider = providers[0]
    assert "Authorization" not in _sent_headers(provider)


def test_custom_provider_key_is_still_sent(monkeypatch):
    providers = _providers(
        monkeypatch,
        {"api_key": "sk-test", "api_base": "http://localhost:11434/v1"},
    )
    _, provider = providers[0]
    assert _sent_headers(provider)["Authorization"] == "Bearer sk-test"


def test_custom_provider_without_api_base_stays_disabled(monkeypatch):
    assert _providers(monkeypatch, {"api_key": ""}) == []


def test_keyless_custom_provider_satisfies_skill_requirements(monkeypatch):
    monkeypatch.setenv(
        "SKILL_IMAGE_GENERATION_CUSTOM_PROVIDER",
        json.dumps({"api_base": " http://localhost:11434/v1 "}),
    )
    monkeypatch.delenv("COW_TEST_MISSING_KEY", raising=False)
    entry = _image_skill_entry()
    assert has_custom_provider("image-generation")
    assert should_include_skill(entry)
    assert get_missing_requirements(entry) == {}


def test_custom_provider_without_api_base_does_not_satisfy_skill(monkeypatch):
    monkeypatch.setenv(
        "SKILL_IMAGE_GENERATION_CUSTOM_PROVIDER",
        json.dumps({"api_key": ""}),
    )
    monkeypatch.delenv("COW_TEST_MISSING_KEY", raising=False)
    entry = _image_skill_entry()
    assert not has_custom_provider("image-generation")
    assert not should_include_skill(entry)
    assert get_missing_requirements(entry) == {"anyEnv": ["COW_TEST_MISSING_KEY"]}
