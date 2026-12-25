"""Code blocks in the user's memory must survive the model's answer being cleaned.

Every code fence was removed from the answer, so the nightly Deep Dream turned
a command block in MEMORY.md into loose lines, and ``# comment`` into a heading.
Only the fence the model puts around its whole answer has to go.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.memory.summarizer import MemoryFlushManager
from common.timezone import now_in_timezone

MEMORY = """- The user deploys from the main branch
- Deploy command:

```bash
# build first
pnpm build
```"""
DIARY = "A quiet night."


class _FixedModel:
    def __init__(self, content):
        self.content = content

    def call(self, request):
        return {"choices": [{"message": {"content": self.content}}]}


def _dream(workspace, answer):
    (workspace / "MEMORY.md").write_text(MEMORY + "\n", encoding="utf-8")
    today = now_in_timezone().strftime("%Y-%m-%d")
    (workspace / "memory").mkdir()
    (workspace / "memory" / f"{today}.md").write_text("- deployed\n", encoding="utf-8")
    assert MemoryFlushManager(workspace, _FixedModel(answer)).deep_dream(force=True)
    diary = (workspace / "memory" / "dreams" / f"{today}.md").read_text(encoding="utf-8")
    return (workspace / "MEMORY.md").read_text(encoding="utf-8"), diary


@pytest.mark.parametrize("answer", [
    f"[MEMORY]\n{MEMORY}\n\n[DREAM]\n{DIARY}",
    f"```\n[MEMORY]\n{MEMORY}\n\n[DREAM]\n{DIARY}\n```",
    f"```\n[MEMORY]\n{MEMORY}\n```\n\n```\n[DREAM]\n{DIARY}\n```",
    f"[MEMORY]\n```markdown\n{MEMORY}\n```\n\n[DREAM]\n```\n{DIARY}\n```",
    f"````markdown\n[MEMORY]\n{MEMORY}\n\n[DREAM]\n{DIARY}\n````",
], ids=["bare", "around-all", "around-each", "inside-sections", "longer-fence"])
def test_deep_dream_keeps_code_blocks_and_drops_the_wrapper(tmp_path, answer):
    memory, diary = _dream(tmp_path, answer)

    assert memory == MEMORY + "\n"
    assert DIARY in diary
    assert "```" not in diary


@pytest.mark.parametrize("text", [
    "```bash\nmake\n```",
    "```bash\nmake\n```\n\nthen\n\n```\nmake install\n```",
    "- step\n  ```\n  make\n  ```",
    "- use ``` to open a block",
])
def test_summary_keeps_its_own_code_blocks(text):
    clean = MemoryFlushManager._clean_summary_output

    assert clean(text) == text
    assert clean(f"[DAILY]\n{text}\n[MEMORY]\nold section") == text


@pytest.mark.parametrize("raw", [
    "```\n- shipped the release\n```",
    "```markdown\n- shipped the release\n```",
    "```\n[DAILY]\n- shipped the release\n```",
])
def test_summary_drops_the_wrapping_fence(raw):
    assert MemoryFlushManager._clean_summary_output(raw) == "- shipped the release"
