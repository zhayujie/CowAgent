"""A custom vision provider works without an API key (e.g. Ollama, LM Studio)."""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.tools.vision.vision import Vision  # noqa: E402


def _build(monkeypatch, entry):
    values = {"custom_providers": [dict(entry, id="local01", model="llava")]}
    monkeypatch.setattr("models.custom_provider.conf", lambda: dict(values))
    return Vision()._build_custom_provider("custom:local01")


def _sent_headers(provider):
    with mock.patch("requests.post") as post:
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"choices": [{"message": {"content": "a cat"}}]}
        Vision()._call_api(provider, "llava", "what is this?", {"type": "image_url"})
    return post.call_args.kwargs["headers"]


@pytest.mark.parametrize("entry", [{"api_key": ""}, {}])
def test_keyless_custom_provider_sends_no_authorization(monkeypatch, entry):
    provider = _build(monkeypatch, dict(entry, api_base="http://localhost:11434/v1"))
    assert provider is not None
    assert "Authorization" not in _sent_headers(provider)


def test_custom_provider_key_is_still_sent(monkeypatch):
    provider = _build(monkeypatch, {"api_key": "sk-test", "api_base": "http://localhost:11434/v1"})
    assert _sent_headers(provider)["Authorization"] == "Bearer sk-test"


def test_custom_provider_without_api_base_stays_disabled(monkeypatch):
    assert _build(monkeypatch, {"api_key": ""}) is None
