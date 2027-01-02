"""ModelScope image-generation provider routing and task protocol."""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from config import CONFIG_TO_ENV

SCRIPT_PATH = (
    Path(__file__).parents[1]
    / "skills"
    / "image-generation"
    / "scripts"
    / "generate.py"
)
SPEC = importlib.util.spec_from_file_location(
    "modelscope_image_generation_script",
    SCRIPT_PATH,
)
image_generation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(image_generation)


def test_config_maps_modelscope_credentials_for_skill_subprocesses():
    assert CONFIG_TO_ENV["modelscope_api_key"] == "MODELSCOPE_API_KEY"
    assert CONFIG_TO_ENV["modelscope_base_url"] == "MODELSCOPE_API_BASE"


def test_explicit_provider_id_routes_to_modelscope_and_keeps_late_order(monkeypatch):
    monkeypatch.setenv("MODELSCOPE_API_KEY", "modelscope-key")
    monkeypatch.setenv("MODELSCOPE_API_BASE", "https://modelscope.example.test/v1")

    providers = image_generation._build_providers(
        "Qwen/Qwen-Image-2.1-Turbo",
        provider_id="modelscope",
    )

    assert [(label, provider.model, provider.api_base) for label, provider in providers] == [
        ("ModelScope", "Qwen/Qwen-Image-2.1-Turbo", "https://modelscope.example.test/v1")
    ]
    assert isinstance(providers[0][1], image_generation.ModelScopeProvider)
    order = image_generation._DEFAULT_PROVIDER_ORDER
    assert order.index("MiniMax") < order.index("ModelScope") < order.index("LinkAI")
    assert order.index("ModelScope") < order.index("CowAgent")


def test_provider_submits_and_polls_async_task(monkeypatch, tmp_path):
    create_response = MagicMock(
        status_code=200,
        json=lambda: {"task_id": "task-1"},
    )
    task_response = MagicMock(
        status_code=200,
        json=lambda: {
            "task_status": "SUCCEED",
            "output_images": ["https://images.example.test/generated.png"],
        },
    )
    post = MagicMock(return_value=create_response)
    get = MagicMock(return_value=task_response)
    provider = image_generation.ModelScopeProvider(
        "modelscope-key",
        "https://modelscope.example.test/v1/",
        "Qwen/Qwen-Image-2.1-Turbo",
    )

    monkeypatch.setattr(image_generation.requests, "post", post)
    monkeypatch.setattr(image_generation.requests, "get", get)
    monkeypatch.setattr(image_generation, "_load_image", lambda url: b"image-bytes")
    monkeypatch.setattr(
        image_generation,
        "_save_image",
        lambda data, output_dir: str(tmp_path / "generated.png"),
    )
    monkeypatch.setattr(image_generation.time, "sleep", lambda seconds: None)

    paths = provider.generate("a realistic orange cat", output_dir=str(tmp_path))

    assert paths == [str(tmp_path / "generated.png")]
    assert post.call_args.args[0] == "https://modelscope.example.test/v1/images/generations"
    assert post.call_args.kwargs["headers"]["X-ModelScope-Async-Mode"] == "true"
    assert post.call_args.kwargs["json"] == {
        "model": "Qwen/Qwen-Image-2.1-Turbo",
        "prompt": "a realistic orange cat",
    }
    assert get.call_args.args[0] == "https://modelscope.example.test/v1/tasks/task-1"
    assert get.call_args.kwargs["headers"]["X-ModelScope-Task-Type"] == "image_generation"


def test_generate_resolves_size_and_caps_oversize_to_2048(monkeypatch, tmp_path):
    provider = image_generation.ModelScopeProvider(
        "modelscope-key",
        "https://modelscope.example.test/v1",
        "Qwen/Qwen-Image-2.1-Turbo",
    )
    captured = {}

    def fake_post(payload):
        captured.clear()
        captured.update(payload)
        return {"task_id": "task-1"}

    monkeypatch.setattr(provider, "_post_task", fake_post)
    monkeypatch.setattr(provider, "_get_task", lambda task_id: {
        "task_status": "SUCCEED",
        "output_images": ["https://images.example.test/generated.png"],
    })
    monkeypatch.setattr(image_generation, "_load_image", lambda url: b"image-bytes")
    monkeypatch.setattr(
        image_generation, "_save_image", lambda data, output_dir: str(tmp_path / "generated.png")
    )

    provider.generate("a cat", size="1024x1024", output_dir=str(tmp_path))
    assert captured["size"] == "1024x1024"

    provider.generate("a cat", size="2K", aspect_ratio="16:9", output_dir=str(tmp_path))
    assert captured["size"] == "2048x1152"

    # 4K and oversize pixel values are scaled down to the 2048-per-edge limit
    # instead of being rejected by the API.
    provider.generate("a cat", size="4K", aspect_ratio="16:9", output_dir=str(tmp_path))
    assert captured["size"] == "2048x1152"

    provider.generate("a cat", size="3840x2160", output_dir=str(tmp_path))
    assert captured["size"] == "2048x1152"

    provider.generate("a cat", output_dir=str(tmp_path))
    assert "size" not in captured


def test_provider_accepts_base_url_ending_in_chat_completions(monkeypatch):
    provider = image_generation.ModelScopeProvider(
        "modelscope-key",
        "https://modelscope.example.test/v1/chat/completions/",
        "Qwen/Qwen-Image-2.1-Turbo",
    )
    post = MagicMock(
        return_value=MagicMock(status_code=200, json=lambda: {"task_id": "task-1"})
    )
    monkeypatch.setattr(image_generation.requests, "post", post)

    provider._post_task({"model": provider.model, "prompt": "a cat"})

    assert post.call_args.args[0] == "https://modelscope.example.test/v1/images/generations"
