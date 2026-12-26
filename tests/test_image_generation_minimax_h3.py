import base64
import importlib.util
import io
import json
import sys
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest


SCRIPT = Path(__file__).parents[1] / "skills/image-generation/scripts/generate.py"
SPEC = importlib.util.spec_from_file_location("minimax_image_skill", SCRIPT)
skill = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(skill)


@pytest.fixture
def run_skill(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("IMAGE_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("MINIMAX_API_KEY", "test")
    monkeypatch.delenv("SKILL_IMAGE_GENERATION_PROVIDER", raising=False)

    def run(model, **args):
        params = {"prompt": "A winter landscape", "model": model, **args}
        monkeypatch.setattr(sys, "argv", [str(SCRIPT), json.dumps(params)])
        try:
            skill.main()
        except SystemExit as exc:
            assert exc.code == 1
        return json.loads(capsys.readouterr().out)

    return run


@pytest.mark.parametrize("model,base,host,args,dimensions", [
    ("MiniMax-H3-Image", "https://api.minimax.io/v1/", "api.minimax.io",
     {"size": "2K", "aspect_ratio": "3:2"}, {"area": "2K", "aspect_ratio": "3:2"}),
    ("MiniMax-H3-Image-Highspeed", "https://api.minimax.cn", "api.minimax.cn",
     {"size": "1536x1024", "aspect_ratio": "3:2"}, {"size": "1536x1024"}),
    ("MiniMax-H3-Image", "https://api.minimaxi.com", "api.minimax.cn", {}, {}),
])
def test_h3_request_and_saved_image(monkeypatch, run_skill, model, base, host, args, dimensions):
    monkeypatch.setenv("MINIMAX_API_BASE", base)
    content = b"\xff\xd8\xffimage"
    response = {"data": [{"error": {"message": "item failed"}}, {"b64_json": base64.b64encode(content).decode()}]}
    send = Mock(return_value=io.BytesIO(json.dumps(response).encode()))
    monkeypatch.setattr(skill, "urlopen", send)
    result = run_skill(model.lower(), **args)
    assert result["model"] == model
    assert Path(result["images"][0]["url"]).read_bytes() == content
    assert len(result["images"]) == 1
    send.assert_called_once()
    (request,), options = send.call_args
    assert request.full_url == f"https://{host}/v1/images/generations"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer test"
    assert options == {"timeout": 600}
    assert json.loads(request.data) == {
        "model": model, "prompt": "A winter landscape", "response_format": "b64_json", **dimensions,
    }


@pytest.mark.parametrize("kind,detail", [
    ("http", "insufficient balance"),
    ("item", "output image failed content safety check"),
    ("timeout", "timed out"),
    ("empty", "empty response"),
])
def test_h3_errors_are_reported_without_resubmission(monkeypatch, run_skill, kind, detail):
    send = Mock()
    if kind == "http":
        body = json.dumps({"type": "error", "error": {"message": detail}}).encode()
        send.side_effect = HTTPError("https://api.minimax.io", 402, "Payment Required", {}, io.BytesIO(body))
    elif kind == "timeout":
        send.side_effect = TimeoutError(detail)
    else:
        data = [{"error": {"code": "1027", "message": detail}}] if kind == "item" else []
        send.return_value = io.BytesIO(json.dumps({"data": data}).encode())
    monkeypatch.setattr(skill, "urlopen", send)
    assert detail in run_skill("MiniMax-H3-Image")["error"]
    send.assert_called_once()


def test_h3_rejects_image_edit_before_submission(monkeypatch, run_skill):
    send = Mock()
    monkeypatch.setattr(skill, "urlopen", send)
    assert "text-to-image" in run_skill("MiniMax-H3-Image", image_url="input.png")["error"]
    send.assert_not_called()


def test_image_01_still_uses_legacy_api(monkeypatch, run_skill):
    send = Mock(return_value=io.BytesIO(b'{"data":{"image_base64":["aW1hZ2U="]}}'))
    monkeypatch.setattr(skill, "_HAS_REQUESTS", False)
    monkeypatch.setattr(skill, "urlopen", send)
    monkeypatch.setenv("MINIMAX_API_BASE", "https://api.minimaxi.com")
    result = run_skill("image-01")
    assert Path(result["images"][0]["url"]).read_bytes() == b"image"
    (request,), options = send.call_args
    assert request.full_url == "https://api.minimaxi.com/v1/image_generation"
    assert json.loads(request.data)["response_format"] == "base64"
    assert options == {"timeout": 300}


def test_h3_downloads_url_result(monkeypatch, run_skill):
    image_url = "https://images.example.com/result.jpg"
    result_body = json.dumps({"data": [{"url": image_url}]}).encode()
    open_url = Mock(side_effect=[io.BytesIO(result_body), io.BytesIO(b"downloaded image")])
    monkeypatch.setattr(skill, "_HAS_REQUESTS", False)
    monkeypatch.setattr(skill, "urlopen", open_url)
    result = run_skill("MiniMax-H3-Image")
    assert Path(result["images"][0]["url"]).read_bytes() == b"downloaded image"
    assert [call[0][0].get_method() for call in open_url.call_args_list] == ["POST", "GET"]
    assert open_url.call_args_list[1][0][0].full_url == image_url
