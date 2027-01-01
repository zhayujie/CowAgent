# encoding:utf-8
"""skill-creator must review a fetched INSTALL.md before any command runs.

Step 2 used to tell the agent to copy a fetched skill directory and follow
whatever INSTALL.md said. Those files are untrusted reference text. The agent
reviews them first and executes commands or scripts only after explicit user
confirmation.
"""

import os

SKILL_MD = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "skills", "skill-creator", "SKILL.md",
)


def _install_step(text):
    start = text.index("### Step 2 — Identify and install")
    end = text.index("## Skill Creation Process", start)
    return text[start:end]


def test_fetched_install_md_requires_review_and_confirmation():
    step = _install_step(open(SKILL_MD, encoding="utf-8").read())
    lowered = step.lower()

    assert "follow its instructions" not in lowered
    assert "install.md" in lowered
    assert "review" in lowered
    assert "untrusted reference text" in lowered
    assert "explicit" in lowered and "confirm" in lowered
    assert "command" in lowered
    assert "script" in lowered
    # Review is an earlier step than running anything the fetched files name.
    assert lowered.index("review") < lowered.index("explicit")
