"""`dashscope_api_base` holds the SDK form (`https://<host>/api/v1`), which
memory embeddings and the image-generation skill have to adapt to their own
endpoints. The skill's MiniMax provider has the same issue with a `/v1` base."""

import importlib.util
from pathlib import Path

import pytest

import config
from agent.memory.embedding import factory

_SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "image-generation" / "scripts" / "generate.py"
_spec = importlib.util.spec_from_file_location("image_generate_dashscope_base", _SCRIPT)
generate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generate)

HOST = "https://dashscope-intl.aliyuncs.com"
DEFAULT = "https://dashscope.aliyuncs.com/compatible-mode/v1"


@pytest.mark.parametrize("configured, expected", [
    ("", DEFAULT),
    (None, DEFAULT),
    (f"{HOST}/api/v1", f"{HOST}/compatible-mode/v1"),
    (f" {HOST}/api/v1/ ", f"{HOST}/compatible-mode/v1"),
    (f"{HOST}/compatible-mode/v1", f"{HOST}/compatible-mode/v1"),
    (HOST, f"{HOST}/compatible-mode/v1"),
])
def test_embedding_base_follows_dashscope_api_base(monkeypatch, configured, expected):
    monkeypatch.setattr(config, "config", config.Config({"dashscope_api_base": configured}))

    assert factory._resolve_api_base("dashscope", DEFAULT) == expected


@pytest.mark.parametrize("configured", [
    HOST,
    f"{HOST}/api/v1",
    f"{HOST}/api/v1/",
    f"{HOST}/compatible-mode/v1",
])
def test_qwen_image_url_has_one_api_version_segment(monkeypatch, configured):
    urls = []

    def fake_post(url, **kwargs):
        urls.append(url)
        raise RuntimeError("stop after the request")

    monkeypatch.setattr(generate, "_HAS_REQUESTS", True)
    monkeypatch.setattr(generate, "requests", type("R", (), {"post": staticmethod(fake_post)}), raising=False)

    with pytest.raises(RuntimeError):
        generate.QwenProvider("key", configured, "").generate("a cat")

    assert urls == [f"{HOST}/api/v1/services/aigc/multimodal-generation/generation"]


@pytest.mark.parametrize("configured", [
    "https://api.minimaxi.com",
    "https://api.minimaxi.com/v1",
    "https://api.minimaxi.com/v1/",
])
def test_minimax_image_url_has_one_api_version_segment(monkeypatch, configured):
    urls = []

    def fake_post(url, **kwargs):
        urls.append(url)
        raise RuntimeError("stop after the request")

    monkeypatch.setattr(generate, "_HAS_REQUESTS", True)
    monkeypatch.setattr(generate, "requests", type("R", (), {"post": staticmethod(fake_post)}), raising=False)

    with pytest.raises(RuntimeError):
        generate.MinimaxProvider("key", configured, "").generate("a cat")

    assert urls == ["https://api.minimaxi.com/v1/image_generation"]


@pytest.mark.parametrize("configured, expected", [
    (f"{HOST}/api/v1", f"{HOST}/api/v1"),
    (f" {HOST}/api/v1/ ", f"{HOST}/api/v1"),
    (f"{HOST}/compatible-mode/v1", f"{HOST}/api/v1"),
])
def test_chat_sdk_base_takes_either_form(monkeypatch, configured, expected):
    pytest.importorskip("dashscope")
    from models.dashscope import dashscope_bot

    monkeypatch.setattr(dashscope_bot, "conf", lambda: {"dashscope_api_base": configured})
    monkeypatch.setattr(dashscope_bot.dashscope, "base_http_api_url", "unset", raising=False)
    dashscope_bot.DashscopeBot._apply_base_url()

    assert dashscope_bot.dashscope.base_http_api_url == expected
