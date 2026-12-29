"""Vision appends /v1 only to a base URL that has no version in its path."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.tools.vision.vision import Vision  # noqa: E402


@pytest.mark.parametrize("api_base", [
    "https://api.openai.com/v1",
    "https://ark.cn-beijing.volces.com/api/v3",
    "https://open.bigmodel.cn/api/paas/v4",
    # Gemini's OpenAI-compatible endpoint: the version is not the last segment.
    "https://generativelanguage.googleapis.com/v1beta/openai",
])
def test_versioned_base_is_kept(api_base):
    assert Vision._ensure_v1(api_base) == api_base


@pytest.mark.parametrize("api_base, expected", [
    ("https://api.link-ai.tech", "https://api.link-ai.tech/v1"),
    ("https://api.link-ai.tech/", "https://api.link-ai.tech/v1"),
    # The host name is not a path segment, even when it starts with "v".
    ("http://vllm:8000", "http://vllm:8000/v1"),
    ("https://vip.example.com", "https://vip.example.com/v1"),
])
def test_unversioned_base_gets_v1(api_base, expected):
    assert Vision._ensure_v1(api_base) == expected


def test_custom_gemini_provider_posts_to_its_own_endpoint(monkeypatch):
    base = "https://generativelanguage.googleapis.com/v1beta/openai"
    values = {"custom_providers": [{"id": "gem01", "api_key": "k", "api_base": base,
                                    "model": "gemini-2.5-flash"}]}
    monkeypatch.setattr("models.custom_provider.conf", lambda: dict(values))
    provider = Vision()._build_custom_provider("custom:gem01")
    assert provider.api_base == base
