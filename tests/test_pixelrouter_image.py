import json
import runpy
import sys
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/image-generation/scripts"
sys.path.insert(0, str(SCRIPTS))
import pixelrouter as client

sys.path.pop(0)


def render(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["generate.py", '{"prompt":"lake","provider":"pixelrouter"}'])
    runpy.run_path(str(SCRIPTS / "generate.py"), run_name="__main__")
    (img_path,) = tmp_path.rglob("*.png")
    with Image.open(img_path) as img:
        assert img.size == (2, 3)


KEY = "pr_test_" + "a" * 48
JOB = "gen_00000000-0000-0000-0000-000000000001"
QUOTE = dict(sandbox=True, model="test/image", type="image", cost_usd=0.04)
DONE = dict(QUOTE, id=JOB, status="completed", output="/media/fixture.png")


def mock_api(monkeypatch, responses):
    monkeypatch.setenv("PIXELROUTER_API_KEY", KEY)
    monkeypatch.setenv("PIXELROUTER_MAX_USD", "0.25")
    calls = []

    def read(host, path, headers, payload=None, timeout=30, **kwargs):
        calls.append(path)
        assert host == "pixelrouter.ai"
        if path.startswith("/media/"):
            assert not headers
            b = BytesIO()
            Image.new("RGB", (2, 3)).save(b, format="PNG")
            return b.getvalue()
        assert headers["Authorization"] == "Bearer " + KEY
        if path == "/v1/generations":
            assert headers["Idempotency-Key"]
            assert json.loads(payload)["max_cost"] == 0.04
        return json.dumps(responses.pop(0)).encode()

    monkeypatch.setattr(client, "_read", read)
    monkeypatch.setattr(client, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda _: None))
    return calls


def test_render(monkeypatch, tmp_path):
    # A per-call Pixel Router selection must not inherit a Gemini default.
    monkeypatch.setenv("SKILL_IMAGE_GENERATION_PROVIDER", "gemini")
    monkeypatch.setenv("SKILL_IMAGE_GENERATION_MODEL", "gemini-3-pro-image-preview")
    real_sleep = time.sleep
    calls = mock_api(monkeypatch, [QUOTE, QUOTE, dict(id=JOB, status="pending", sandbox=True), DONE])
    assert time.sleep is real_sleep
    render(tmp_path, monkeypatch)
    assert calls == ["/v1/quotes", "/v1/quotes", "/v1/generations", "/v1/generations/" + JOB, "/media/fixture.png"]


def test_pinned_pixelrouter_model(monkeypatch, tmp_path):
    monkeypatch.setenv("SKILL_IMAGE_GENERATION_PROVIDER", "pixelrouter")
    monkeypatch.setenv("SKILL_IMAGE_GENERATION_MODEL", "test/image")
    calls = mock_api(monkeypatch, [QUOTE, DONE])
    render(tmp_path, monkeypatch)
    assert calls == ["/v1/quotes", "/v1/generations", "/media/fixture.png"]


def test_budget(monkeypatch):
    calls = mock_api(monkeypatch, [dict(QUOTE, cost_usd=2)])
    with pytest.raises(ValueError):
        client.generate_image("lake")
    assert calls == ["/v1/quotes"]


def test_uncertain_job(monkeypatch):
    calls = mock_api(monkeypatch, [QUOTE, QUOTE, dict(DONE, id="bad")])
    with pytest.raises(RuntimeError, match="before retrying"):
        client.generate_image("lake")
    assert calls.count("/v1/generations") == 1
