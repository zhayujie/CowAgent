"""Vision reports the provider's error text when the error field is a plain string."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.tools.vision import vision as vision_module  # noqa: E402
from agent.tools.vision.vision import Vision, VisionProvider  # noqa: E402


class _Response:
    status_code = 200
    text = ""

    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body


IMAGE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}


@pytest.mark.parametrize("error", [
    "model 'gpt-4o' is not available on this server",
    {"message": "model 'gpt-4o' is not available on this server"},
])
def test_error_text_reaches_the_result(monkeypatch, error):
    monkeypatch.setattr(vision_module.requests, "post",
                        lambda *a, **kw: _Response({"error": error}))
    provider = VisionProvider(name="openai", api_key="k", api_base="https://relay.example.com/v1")

    result = Vision()._call_with_fallback([provider], "gpt-4o", "what is this?", IMAGE)

    assert result.status == "error"
    assert "model 'gpt-4o' is not available on this server" in result.result
    assert "has no attribute" not in result.result
