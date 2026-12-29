"""Section markers in Deep Dream and summary output may appear in either order.

When a model outputs [DREAM] before [MEMORY], slicing from [MEMORY] to
raw.index("[DREAM]") produced an empty slice, so Deep Dream discarded the
updated memory and leaked the [MEMORY] section into the dream diary. The same
slicing bug in _clean_summary_output dropped [DAILY] when [MEMORY] came first.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.memory.summarizer import MemoryFlushManager
from common.timezone import now_in_timezone

MEMORY = "- User prefers Python\n- Deploy from main"
DIARY = "A quiet night."


class _FixedModel:
    def __init__(self, content):
        self.content = content

    def call(self, request):
        return {"choices": [{"message": {"content": self.content}}]}


@pytest.mark.parametrize("answer", [
    f"[DREAM]\n{DIARY}\n\n[MEMORY]\n{MEMORY}",
    f"```\n[DREAM]\n{DIARY}\n\n[MEMORY]\n{MEMORY}\n```",
    f"```\n[DREAM]\n{DIARY}\n```\n\n```\n[MEMORY]\n{MEMORY}\n```",
], ids=["bare", "around-all", "around-each"])
def test_deep_dream_handles_dream_before_memory(tmp_path, answer):
    (tmp_path / "MEMORY.md").write_text("- old item\n", encoding="utf-8")
    today = now_in_timezone().strftime("%Y-%m-%d")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / f"{today}.md").write_text("- worked on python\n", encoding="utf-8")

    ok = MemoryFlushManager(tmp_path, _FixedModel(answer)).deep_dream(force=True)

    assert ok is True
    assert (tmp_path / "MEMORY.md").read_text(encoding="utf-8") == MEMORY + "\n"
    diary = (tmp_path / "memory" / "dreams" / f"{today}.md").read_text(encoding="utf-8")
    assert DIARY in diary
    assert "[MEMORY]" not in diary
    assert "User prefers Python" not in diary


def test_parse_dream_output_keeps_standard_and_single_section_inputs():
    parse = MemoryFlushManager._parse_dream_output

    assert parse(f"[MEMORY]\n{MEMORY}\n\n[DREAM]\n{DIARY}") == (MEMORY, DIARY)
    assert parse(f"[MEMORY]\n{MEMORY}\n[DREAM]\nTidied [MEMORY] today.") == (MEMORY, "Tidied [MEMORY] today.")
    assert parse(f"[MEMORY]\n{MEMORY}") == (MEMORY, "")
    assert parse(f"[DREAM]\n{DIARY}") == ("", DIARY)
    assert parse("plain text") == ("", "")


def test_clean_summary_output_handles_memory_before_daily():
    clean = MemoryFlushManager._clean_summary_output

    assert clean("[MEMORY]\n- old pref\n\n[DAILY]\n- shipped release") == "- shipped release"
    assert clean("```\n[MEMORY]\n- old pref\n\n[DAILY]\n- shipped release\n```") == "- shipped release"
    assert clean("[DAILY]\n- shipped release\n\n[MEMORY]\n- old pref") == "- shipped release"
    assert clean("- shipped release\n\n[MEMORY]\n- old pref") == "- shipped release"
    assert clean("[MEMORY]\n- old pref") == ""
