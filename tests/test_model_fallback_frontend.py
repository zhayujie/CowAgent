"""A reply that switched to a fallback model must say so in the chat."""

from pathlib import Path
from types import SimpleNamespace

from channel.web.web_channel import WebChannel


ROOT = Path(__file__).parents[1]


def _callback(published):
    channel = SimpleNamespace(
        sse_streams={"req": object()},
        _publish_sse_event=lambda request_id, item: published.append(item),
    )
    return WebChannel.__wrapped__._make_sse_callback(channel, "req")


def test_web_sse_forwards_the_fallback_model():
    published = []
    _callback(published)({
        "type": "model_fallback",
        "data": {"model": "backup-model", "reason": "HTTP 400"},
    })

    assert published == [{"type": "model_fallback", "model": "backup-model", "reason": "HTTP 400"}]


def test_a_long_reason_is_truncated():
    published = []
    _callback(published)({
        "type": "model_fallback",
        "data": {"model": "backup-model", "reason": "x" * 5000},
    })

    assert len(published[0]["reason"]) == 1000


def test_web_and_desktop_render_the_fallback_event():
    web = (ROOT / "channel/web/static/js/chat/send.js").read_text(encoding="utf-8")
    desktop_store = (ROOT / "desktop/src/renderer/src/store/chatStore.ts").read_text(encoding="utf-8")
    desktop_steps = (
        ROOT / "desktop/src/renderer/src/components/MessageSteps.tsx"
    ).read_text(encoding="utf-8")

    assert "item.type === 'model_fallback'" in web
    assert "case 'model_fallback':" in desktop_store
    assert "step.type === 'fallback'" in desktop_steps
