"""Approval points: where in the work a task stops and checks with the user,
written in the user's own words ("show me the PR summary before merging").

The points go into the task's brief; the model pauses at each one through the
``request_approval`` tool. Hard limits on what a task may do are its
permission mode's job, not this list's.
"""

from __future__ import annotations

from typing import Any, Iterable, List

from common import i18n

MAX_CHECKPOINTS = 10
CHECKPOINT_LIMIT = 200


def normalize_checkpoints(raw: Any) -> List[str]:
    """Non-empty, trimmed, de-duplicated checkpoint texts, in the given order."""
    if isinstance(raw, str):
        raw = raw.splitlines()
    seen, result = set(), []
    for item in raw or []:
        text = " ".join(str(item or "").split())[:CHECKPOINT_LIMIT]
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result[:MAX_CHECKPOINTS]


def brief_note(checkpoints: Iterable[str]) -> str:
    """What the task's brief tells the model about checking with the user."""
    points = normalize_checkpoints(list(checkpoints or []))
    if not points:
        return ""
    listed = "\n".join(f"- {p}" for p in points)
    return i18n.t(
        f"用户要求在这些节点先确认再继续：\n{listed}\n"
        "到达其中一个节点时，调用 request_approval，把用户需要判断的内容写清楚，然后结束本轮；"
        "用户决定后任务会接着执行。",
        f"The user wants to check in at these points before you go on:\n{listed}\n"
        "When you reach one, call request_approval with what they need to decide, then end "
        "the turn; the task carries on once they decide.",
    )
