"""The vision tool must keep a provider's answer when ``usage`` is JSON null.

Some OpenAI-compatible gateways return ``"usage": null``. The token counts are
bookkeeping, so the answer is returned with zeroed counts instead of being
dropped as a provider failure.
"""
from types import SimpleNamespace

from agent.tools.vision import vision as module
from agent.tools.vision.vision import Vision, VisionProvider


def _describe(monkeypatch, usage):
    calls = []
    payload = {"choices": [{"message": {"content": "A cat"}}], "usage": usage}

    def post(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(status_code=200, json=lambda: payload)

    monkeypatch.setattr(module.requests, "post", post)
    providers = [
        VisionProvider(name, "fake-key", f"https://{name}.invalid/v1")
        for name in ("first", "second")
    ]
    return Vision()._call_with_fallback(providers, "fake-model", "Question", {}), calls


def test_null_usage_keeps_the_answer(monkeypatch):
    result, calls = _describe(monkeypatch, None)

    assert result.status == "success", result.result
    assert result.result == {
        "model": "fake-model",
        "provider": "first",
        "content": "A cat",
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
    assert calls == ["https://first.invalid/v1/chat/completions"]


def test_reported_usage_is_passed_through(monkeypatch):
    usage = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    result, _ = _describe(monkeypatch, usage)

    assert result.status == "success"
    assert result.result["usage"] == usage
