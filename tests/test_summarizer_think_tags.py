"""A reasoning model's leading ``<think>`` block must not reach memory.

Some OpenAI-compatible servers return the reasoning inline in ``content``.
The summary and Deep Dream paths wrote it to the daily file and MEMORY.md.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.memory.summarizer import MemoryFlushManager

WINDOW = [
    {"role": "user", "content": [{"type": "text", "text": "should the cache use copy-on-write?"}]},
    {"role": "assistant", "content": [{"type": "text", "text": "Yes, it keeps readers lock-free."}]},
]


class _FixedModel:
    def __init__(self, content):
        self.content = content

    def call(self, request):
        return {"choices": [{"message": {"content": self.content}}]}


def _flush(workspace, answer):
    manager = MemoryFlushManager(workspace, _FixedModel(answer))
    injected = []
    if manager.flush_from_messages(WINDOW, context_summary_callback=injected.append):
        manager._last_flush_thread.join(timeout=30)
    written = "".join(p.read_text(encoding="utf-8") for p in workspace.glob("memory/*.md"))
    return written, injected


def test_flush_drops_the_reasoning_block(tmp_path):
    written, injected = _flush(
        tmp_path, "<think>\nsecret reasoning\n</think>\n\n- the user picked copy-on-write"
    )

    assert injected == ["- the user picked copy-on-write"]
    assert "secret reasoning" not in written


def test_flush_treats_reasoning_followed_by_none_as_nothing_to_record(tmp_path):
    written, injected = _flush(tmp_path, "<think>small talk only</think>\n\nNone")

    assert injected == []
    assert written == ""


def test_flush_drops_an_unclosed_reasoning_block(tmp_path):
    written, injected = _flush(tmp_path, "<think>\ncut-off reasoning")

    assert "cut-off reasoning" not in written
    assert all("cut-off reasoning" not in s for s in injected)


def test_flush_keeps_a_think_tag_quoted_inside_the_summary(tmp_path):
    answer = "- the proxy wraps reasoning in <think>...</think> tags"

    _, injected = _flush(tmp_path, answer)

    assert injected == [answer]


def test_deep_dream_ignores_markers_inside_the_reasoning(tmp_path):
    (tmp_path / "MEMORY.md").write_text("- old fact\n", encoding="utf-8")
    daily = tmp_path / "memory" / f"{datetime.now():%Y-%m-%d}.md"
    daily.parent.mkdir()
    daily.write_text("- talked about the cache\n", encoding="utf-8")
    manager = MemoryFlushManager(
        tmp_path,
        _FixedModel(
            "<think>I must emit [MEMORY] then [DREAM].</think>\n"
            "[MEMORY]\n- distilled fact\n[DREAM]\ndiary"
        ),
    )

    assert manager.deep_dream(force=True)
    assert (tmp_path / "MEMORY.md").read_text(encoding="utf-8") == "- distilled fact\n"
